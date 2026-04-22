from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
from datetime import datetime
from app.core.security import get_current_user, require_faculty
from app.models.user import User
from app.models.exam import Exam
from app.models.attempt import Attempt, SectionAttempt, QuestionAnswer
from app.services.code_service import run_test_cases

router = APIRouter(prefix="/attempts", tags=["Attempts"])


class StartAttemptSchema(BaseModel):
    exam_id: str
    entry_password: Optional[str] = None


class SubmitAnswerSchema(BaseModel):
    section_index: int
    question_index: int
    selected_option: Optional[int] = None
    code_submission: Optional[str] = None
    time_spent_seconds: int = 0


class SubmitSectionSchema(BaseModel):
    section_index: int


class RunCodeSchema(BaseModel):
    attempt_id: str
    section_index: int
    question_index: int
    code: str
    language: str
    stdin: str = ""
    run_tests: bool = False


def serialize_attempt(a: Attempt) -> dict:
    d = a.model_dump()
    d["id"] = str(a.id)
    d["exam_id"] = str(a.exam_id)
    d["student_id"] = str(a.student_id)
    return d


@router.post("/start")
async def start_attempt(data: StartAttemptSchema, user: User = Depends(get_current_user)):
    exam = await Exam.get(data.exam_id)
    if not exam or not exam.is_published:
        raise HTTPException(status_code=404, detail="Exam not found")

    if exam.entry_password and exam.entry_password != data.entry_password:
        raise HTTPException(status_code=403, detail="Incorrect answer to entry question")

    if exam.allowed_students and user.id not in exam.allowed_students:
        raise HTTPException(status_code=403, detail="Not authorized for this exam")

    existing = await Attempt.find_one(
        Attempt.exam_id == exam.id,
        Attempt.student_id == user.id,
    )
    if existing:
        if existing.status in ("submitted", "terminated"):
            raise HTTPException(status_code=400, detail="You have already completed this exam")
        return serialize_attempt(existing)

    sections = [
        SectionAttempt(section_index=i)
        for i in range(len(exam.sections))
    ]
    attempt = Attempt(
        exam_id=exam.id,
        student_id=user.id,
        sections=sections,
        status="in_progress",
        started_at=datetime.utcnow(),
        max_score=sum(
            sum(q.marks for q in s.questions) for s in exam.sections
        ),
    )
    await attempt.insert()
    return serialize_attempt(attempt)


@router.post("/answer")
async def save_answer(data: SubmitAnswerSchema, user: User = Depends(get_current_user)):
    # Find active attempt for this user
    attempt = await Attempt.find_one(
        Attempt.student_id == user.id,
        Attempt.status == "in_progress",
    )
    if not attempt:
        raise HTTPException(status_code=404, detail="No active attempt found")

    sec = attempt.sections[data.section_index]
    if sec.status == "submitted":
        raise HTTPException(status_code=400, detail="Section already submitted")

    if sec.status == "not_started":
        sec.status = "in_progress"
        sec.started_at = datetime.utcnow()

    # Upsert answer
    existing = next(
        (a for a in sec.answers if a.question_index == data.question_index), None
    )
    if existing:
        existing.selected_option = data.selected_option
        existing.code_submission = data.code_submission
        existing.time_spent_seconds = data.time_spent_seconds
    else:
        sec.answers.append(
            QuestionAnswer(
                question_index=data.question_index,
                selected_option=data.selected_option,
                code_submission=data.code_submission,
                time_spent_seconds=data.time_spent_seconds,
            )
        )
    await attempt.save()
    return {"message": "Answer saved"}


@router.post("/run-code")
async def run_code(data: RunCodeSchema, user: User = Depends(get_current_user)):
    attempt = await Attempt.get(data.attempt_id)
    if not attempt or str(attempt.student_id) != str(user.id):
        raise HTTPException(status_code=403, detail="Access denied")

    exam = await Exam.get(str(attempt.exam_id))
    section = exam.sections[data.section_index]
    question = section.questions[data.question_index]

    if data.run_tests:
        results = await run_test_cases(data.language, data.code, question.test_cases)
        return {"test_results": results}
    else:
        from app.services.code_service import execute_code
        result = await execute_code(data.language, data.code, stdin=data.stdin)
        return {
            "output": result.get("run", {}).get("stdout", ""),
            "stderr": result.get("run", {}).get("stderr", ""),
            "compile_output": result.get("compile", {}).get("output", ""),
        }


@router.post("/submit-section")
async def submit_section(data: SubmitSectionSchema, user: User = Depends(get_current_user)):
    attempt = await Attempt.find_one(
        Attempt.student_id == user.id,
        Attempt.status == "in_progress",
    )
    if not attempt:
        raise HTTPException(status_code=404, detail="No active attempt found")

    exam = await Exam.get(str(attempt.exam_id))
    section_data = exam.sections[data.section_index]
    sec = attempt.sections[data.section_index]
    sec.status = "submitted"
    sec.submitted_at = datetime.utcnow()

    # Auto-grade MCQ
    for ans in sec.answers:
        q = section_data.questions[ans.question_index]
        if q.question_type == "mcq" and ans.selected_option is not None:
            opts = q.options
            if 0 <= ans.selected_option < len(opts):
                if opts[ans.selected_option].get("is_correct"):
                    ans.is_correct = True
                    ans.marks_awarded = q.marks
                else:
                    ans.is_correct = False
                    ans.marks_awarded = 0

    await attempt.save()
    return {"message": "Section submitted"}


@router.post("/submit")
async def submit_exam(user: User = Depends(get_current_user)):
    attempt = await Attempt.find_one(
        Attempt.student_id == user.id,
        Attempt.status == "in_progress",
    )
    if not attempt:
        raise HTTPException(status_code=404, detail="No active attempt found")

    exam = await Exam.get(str(attempt.exam_id))
    # Grade all unsubmitted sections
    for i, sec in enumerate(attempt.sections):
        if sec.status != "submitted":
            section_data = exam.sections[i]
            for ans in sec.answers:
                q = section_data.questions[ans.question_index]
                if q.question_type == "mcq" and ans.selected_option is not None:
                    opts = q.options
                    if opts[ans.selected_option].get("is_correct"):
                        ans.is_correct = True
                        ans.marks_awarded = q.marks
            sec.status = "submitted"
            sec.submitted_at = datetime.utcnow()

    attempt.status = "submitted"
    attempt.submitted_at = datetime.utcnow()
    attempt.total_score = sum(
        ans.marks_awarded
        for sec in attempt.sections
        for ans in sec.answers
    )
    await attempt.save()
    return {
        "message": "Exam submitted",
        "total_score": attempt.total_score,
        "max_score": attempt.max_score,
    }


@router.get("/my/{exam_id}")
async def my_attempt(exam_id: str, user: User = Depends(get_current_user)):
    attempt = await Attempt.find_one(
        Attempt.exam_id == user.id,
        Attempt.student_id == user.id,
    )
    if not attempt:
        return None
    return serialize_attempt(attempt)


@router.get("/results/{attempt_id}")
async def get_results(attempt_id: str, user: User = Depends(get_current_user)):
    attempt = await Attempt.get(attempt_id)
    if not attempt:
        raise HTTPException(status_code=404, detail="Attempt not found")
    if str(attempt.student_id) != str(user.id) and user.role not in ("faculty", "admin"):
        raise HTTPException(status_code=403, detail="Access denied")

    exam = await Exam.get(str(attempt.exam_id))
    return {
        **serialize_attempt(attempt),
        "exam_title": exam.title,
    }


@router.get("/exam/{exam_id}/all")
async def all_attempts_for_exam(exam_id: str, faculty: User = Depends(require_faculty)):
    exam = await Exam.get(exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Exam not found")
    if str(exam.created_by) != str(faculty.id) and faculty.role != "admin":
        raise HTTPException(status_code=403, detail="Access denied")
    attempts = await Attempt.find(Attempt.exam_id == exam.id).to_list()
    result = []
    for a in attempts:
        student = await User.get(str(a.student_id))
        result.append({
            **serialize_attempt(a),
            "student_name": student.name if student else "Unknown",
            "student_email": student.email if student else "",
        })
    return result

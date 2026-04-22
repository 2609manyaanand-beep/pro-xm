from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from typing import List, Optional, Any, Dict
from datetime import datetime
from bson import ObjectId
from app.core.security import get_current_user, require_faculty
from app.models.user import User
from app.models.user import User
from app.models.faculty_user import FacultyUser
from app.models.exam import Exam, Section, Question, ProctoringConfig

router = APIRouter(prefix="/exams", tags=["Exams"])


# ── Schemas ───────────────────────────────────────────────────────────────────

class ProctoringConfigSchema(BaseModel):
    face_detection: bool = True
    multi_face_check: bool = True
    window_switch_ban: bool = True
    keyboard_restriction: bool = True
    max_warnings: int = 3
    auto_submit_on_max_warnings: bool = True
    fullscreen_required: bool = True


class QuestionSchema(BaseModel):
    question_text: str
    question_type: str = "mcq"
    options: List[Dict[str, Any]] = []
    starter_code: Optional[str] = None
    language: Optional[str] = "python"
    test_cases: List[Dict[str, Any]] = []
    marks: int = 1
    time_limit_seconds: int = 60


class SectionSchema(BaseModel):
    title: str
    description: Optional[str] = None
    time_limit_minutes: int = 30
    time_per_question_seconds: int = 60
    questions: List[QuestionSchema] = []
    proctoring: ProctoringConfigSchema = ProctoringConfigSchema()
    order: int = 0


class ExamCreateSchema(BaseModel):
    title: str
    description: Optional[str] = None
    sections: List[SectionSchema] = []
    is_published: bool = False
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    allowed_students: List[str] = []
    shuffle_questions: bool = False
    shuffle_options: bool = False
    show_result_immediately: bool = False


def section_to_doc(s: SectionSchema) -> Section:
    questions = [
        Question(
            question_text=q.question_text,
            question_type=q.question_type,
            options=q.options,
            starter_code=q.starter_code,
            language=q.language,
            test_cases=q.test_cases,
            marks=q.marks,
            time_limit_seconds=q.time_limit_seconds,
        )
        for q in s.questions
    ]
    proctoring = ProctoringConfig(**s.proctoring.model_dump())
    return Section(
        title=s.title,
        description=s.description,
        time_limit_minutes=s.time_limit_minutes,
        time_per_question_seconds=s.time_per_question_seconds,
        questions=questions,
        proctoring=proctoring,
        order=s.order,
    )


def serialize_exam(exam: Exam) -> dict:
    d = exam.model_dump()
    d["id"] = str(exam.id)
    d["created_by"] = str(exam.created_by)
    d["allowed_students"] = [str(s) for s in exam.allowed_students]
    return d


# ── Routes ────────────────────────────────────────────────────────────────────

@router.post("/")
async def create_exam(data: ExamCreateSchema, faculty: FacultyUser = Depends(require_faculty)):
    sections = [section_to_doc(s) for s in data.sections]
    allowed = [ObjectId(sid) for sid in data.allowed_students if sid]
    exam = Exam(
        title=data.title,
        description=data.description,
        created_by=faculty.id,
        sections=sections,
        is_published=data.is_published,
        start_time=data.start_time,
        end_time=data.end_time,
        allowed_students=allowed,
        shuffle_questions=data.shuffle_questions,
        shuffle_options=data.shuffle_options,
        show_result_immediately=data.show_result_immediately,
    )
    await exam.insert()
    return serialize_exam(exam)


@router.get("/")
async def list_exams(faculty: FacultyUser = Depends(require_faculty)):
    exams = await Exam.find(Exam.created_by == faculty.id).to_list()
    return [serialize_exam(e) for e in exams]


@router.get("/available")
async def available_exams(user: User = Depends(get_current_user)):
    """Exams available for students to attempt."""
    now = datetime.utcnow()
    # Only show published exams
    query = Exam.find(Exam.is_published == True)
    exams = await query.to_list()
    result = []
    for e in exams:
        # Check if student is allowed
        if e.allowed_students and user.id not in e.allowed_students:
            continue
        
        # Check time window (strict enforcement)
        if e.start_time and now < e.start_time:
            continue
        if e.end_time and now > e.end_time:
            continue
            
        d = {
            "id": str(e.id),
            "title": e.title,
            "description": e.description,
            "section_count": len(e.sections),
            "start_time": e.start_time,
            "end_time": e.end_time,
            "show_result_immediately": e.show_result_immediately,
        }
        result.append(d)
    return result


@router.get("/{exam_id}")
async def get_exam(exam_id: str, faculty: FacultyUser = Depends(require_faculty)):
    exam = await Exam.get(exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Exam not found")
    if str(exam.created_by) != str(faculty.id) and faculty.role != "admin":
        raise HTTPException(status_code=403, detail="Access denied")
    return serialize_exam(exam)


@router.get("/{exam_id}/student")
async def get_exam_for_student(exam_id: str, user: User = Depends(get_current_user)):
    exam = await Exam.get(exam_id)
    if not exam or not exam.is_published:
        raise HTTPException(status_code=404, detail="Exam not found")
    now = datetime.utcnow()
    if exam.start_time and now < exam.start_time:
        raise HTTPException(status_code=403, detail="Exam has not started yet")
    if exam.end_time and now > exam.end_time:
        raise HTTPException(status_code=403, detail="Exam has already ended")

    if exam.allowed_students and user.id not in exam.allowed_students:
        raise HTTPException(status_code=403, detail="Not authorized for this exam")
    # Return sections but hide correct answers
    sections_safe = []
    for sec in exam.sections:
        questions_safe = []
        for q in sec.questions:
            opts = [{"text": o["text"]} for o in q.options]
            test_cases_visible = [
                tc for tc in q.test_cases if not tc.get("is_hidden")
            ]
            questions_safe.append({
                "question_text": q.question_text,
                "question_type": q.question_type,
                "options": opts,
                "starter_code": q.starter_code,
                "language": q.language,
                "test_cases": test_cases_visible,
                "marks": q.marks,
                "time_limit_seconds": q.time_limit_seconds,
            })
        sections_safe.append({
            "title": sec.title,
            "description": sec.description,
            "time_limit_minutes": sec.time_limit_minutes,
            "time_per_question_seconds": sec.time_per_question_seconds,
            "questions": questions_safe,
            "proctoring": sec.proctoring.model_dump(),
        })
    return {
        "id": str(exam.id),
        "title": exam.title,
        "description": exam.description,
        "sections": sections_safe,
        "shuffle_questions": exam.shuffle_questions,
        "shuffle_options": exam.shuffle_options,
    }


@router.put("/{exam_id}")
async def update_exam(
    exam_id: str, data: ExamCreateSchema, faculty: FacultyUser = Depends(require_faculty)
):
    exam = await Exam.get(exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Exam not found")
    if str(exam.created_by) != str(faculty.id) and faculty.role != "admin":
        raise HTTPException(status_code=403, detail="Access denied")

    exam.title = data.title
    exam.description = data.description
    exam.sections = [section_to_doc(s) for s in data.sections]
    exam.is_published = data.is_published
    exam.start_time = data.start_time
    exam.end_time = data.end_time
    exam.allowed_students = [ObjectId(sid) for sid in data.allowed_students if sid]
    exam.shuffle_questions = data.shuffle_questions
    exam.shuffle_options = data.shuffle_options
    exam.show_result_immediately = data.show_result_immediately
    exam.updated_at = datetime.utcnow()
    await exam.save()
    return serialize_exam(exam)


@router.patch("/{exam_id}/publish")
async def toggle_publish(exam_id: str, faculty: FacultyUser = Depends(require_faculty)):
    exam = await Exam.get(exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Exam not found")
    if str(exam.created_by) != str(faculty.id) and faculty.role != "admin":
        raise HTTPException(status_code=403, detail="Access denied")
    exam.is_published = not exam.is_published
    exam.updated_at = datetime.utcnow()
    await exam.save()
    return {"is_published": exam.is_published}


@router.delete("/{exam_id}")
async def delete_exam(exam_id: str, faculty: FacultyUser = Depends(require_faculty)):
    exam = await Exam.get(exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Exam not found")
    if str(exam.created_by) != str(faculty.id) and faculty.role != "admin":
        raise HTTPException(status_code=403, detail="Access denied")
    await exam.delete()
    return {"message": "Exam deleted"}


@router.get("/all/students")
async def list_all_students(faculty: FacultyUser = Depends(require_faculty)):
    students = await User.find(User.role == "student").to_list()
    return [{"id": str(s.id), "name": s.name, "email": s.email} for s in students]

from beanie import init_beanie
from motor.motor_asyncio import AsyncIOMotorClient
from app.core.config import settings
from app.models.user import User
from app.models.faculty_user import FacultyUser
from app.models.exam import Exam
from app.models.attempt import Attempt
from app.models.proctoring_log import ProctoringLog
from app.models.otp import OTPRecord


async def init_db():
    try:
        client = AsyncIOMotorClient(settings.MONGODB_URI)
        await init_beanie(
            database=client[settings.DB_NAME],
            document_models=[User, FacultyUser, Exam, Attempt, ProctoringLog, OTPRecord],
        )
        print(f"✅ Connected to MongoDB: {settings.DB_NAME}")
    except Exception as e:
        print(f"❌ Failed to connect to MongoDB: {e}")

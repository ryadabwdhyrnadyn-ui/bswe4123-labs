import re
from datetime import date, datetime
from typing import Any, Dict, List

COURSE_CODE_PATTERN = re.compile(r"^[A-Z]{2,4}[0-9]{3,4}$")
EXAM_ID_PATTERN = re.compile(r"^EX-[A-Za-z0-9_-]{2,20}$")


def validate_exam_payload(payload: Dict[str, Any]) -> List[str]:
    errors: List[str] = []

    exam_id = payload.get("exam_id")
    if not isinstance(exam_id, str) or not EXAM_ID_PATTERN.match(exam_id.strip()):
        errors.append("exam_id must match pattern ^EX-[A-Za-z0-9_-]{2,20}$ (e.g., EX-101)")

    course_code = payload.get("course_code")
    if not isinstance(course_code, str) or not COURSE_CODE_PATTERN.match(course_code.strip()):
        errors.append("course_code must match pattern ^[A-Z]{2,4}[0-9]{3,4}$ (e.g., BSWE4123)")

    day_val = payload.get("day")
    if not isinstance(day_val, str):
        errors.append("day must be a valid date string in YYYY-MM-DD format")
    else:
        try:
            parsed_day = datetime.strptime(day_val.strip(), "%Y-%m-%d").date()
            if parsed_day < date.today():
                errors.append("day must not be in the past")
        except ValueError:
            errors.append("day must be a valid date in YYYY-MM-DD format")

    start_hour = payload.get("start_hour")
    end_hour = payload.get("end_hour")
    valid_start = isinstance(start_hour, (int, float)) and not isinstance(start_hour, bool)
    valid_end = isinstance(end_hour, (int, float)) and not isinstance(end_hour, bool)

    if not valid_start or not (0 <= start_hour < 24):
        errors.append("start_hour must be a number between 0 and 23")
    if not valid_end or not (0 < end_hour <= 24):
        errors.append("end_hour must be a number between 1 and 24")
    if valid_start and valid_end and end_hour <= start_hour:
        errors.append("end_hour must be after start_hour")

    students = payload.get("students")
    if (
        not isinstance(students, int)
        or isinstance(students, bool)
        or not (1 <= students <= 500)
    ):
        errors.append("students must be an integer between 1 and 500")

    return errors

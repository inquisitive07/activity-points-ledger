"""Departments with their registered-student counts, counted from the student table on every call (never stored).
Dean: every department. HOD: only their own (the same scope as the student directory)."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Department, Role, Student, UserAccount
from app.permissions import require_roles
from app.schemas import DepartmentOut

router = APIRouter(prefix="/departments", tags=["departments"])


@router.get("", response_model=list[DepartmentOut])
def list_departments(user: UserAccount = Depends(require_roles(Role.DEAN, Role.HOD)), db: Session = Depends(get_db)):
    counts = (select(Student.department_code, func.count().label("n")).group_by(Student.department_code).subquery())
    stmt = (select(Department.department_code, Department.department_name, func.coalesce(counts.c.n, 0))
            .outerjoin(counts, counts.c.department_code == Department.department_code)
            .order_by(Department.department_code))
    if user.role == Role.HOD:
        stmt = stmt.where(Department.department_code == user.department_code)
    return [DepartmentOut(department_code=c, department_name=n, students=k) for c, n, k in db.execute(stmt)]

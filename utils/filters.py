"""Metadata filter builders for Qdrant payload filtering."""


def by_department(department: str) -> dict:
    return {"department": department}


def by_year(year: int | str) -> dict:
    return {"year": str(year)}


def by_doc_type(doc_type: str) -> dict:
    return {"doc_type": doc_type}


def by_circular_no(circular_no: str) -> dict:
    return {"circular_no": circular_no}


def combined(
    dept: str | None = None,
    year: int | str | None = None,
    doc_type: str | None = None,
) -> dict | None:
    conditions = []
    if dept:
        conditions.append({"department": dept})
    if year:
        conditions.append({"year": str(year)})
    if doc_type:
        conditions.append({"doc_type": doc_type})
    if not conditions:
        return None
    if len(conditions) == 1:
        return conditions[0]
    return {"$and": conditions}

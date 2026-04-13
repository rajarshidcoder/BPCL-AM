"""
Generic search filter utility — Open/Closed Principle.

HOW TO USE IN A ROUTE FILE
---------------------------
1. Import:
       from app.modules.common.search import apply_search_filter

2. Declare the searchable columns for your model (the ONLY thing that changes
   per module):
       MY_MODULE_SEARCH_FIELDS: list[str] = ["column_a", "column_b"]

3. Wire into your query:
       if search:
           query = apply_search_filter(query, MyModel, search, MY_MODULE_SEARCH_FIELDS)

To add a new searchable column in the future, append its name to the list.
This file (apply_search_filter) is NEVER modified — open for extension,
closed for modification.
"""
from __future__ import annotations

from sqlalchemy import Select, or_, String, cast
from sqlalchemy import inspect as sa_inspect


def apply_search_filter(
    query: Select,
    model,
    search_term: str,
    fields: list[str],
) -> Select:
    """
    Applies a case-insensitive OR ILIKE search across the given model columns.

    Non-string columns (dates, integers, etc.) are automatically cast to VARCHAR
    so the same fields list works without Postgres type errors.
    Relationship attributes and unknown names are silently skipped.

    Args:
        query:       The current SQLAlchemy Select statement.
        model:       The SQLAlchemy model class (e.g. Equipment, Commissioning).
        search_term: Raw search string from the request query parameter.
        fields:      List of string column names on `model` to search across.

    Returns:
        The query with the search WHERE clause appended, or the original query
        unchanged when search_term is empty or no valid fields are provided.
    """
    if not search_term or not fields:
        return query

    term = f"%{search_term.strip()}%"

    # Build a safe set of actual column names (no relationships, no joins)
    try:
        column_attrs = {
            key for key in sa_inspect(model).mapper.column_attrs.keys()
        }
    except Exception:
        column_attrs = None  # fallback: trust hasattr

    conditions = []
    for field in fields:
        # Skip relationship paths (e.g. "created_by__full_name")
        if "__" in field:
            continue
        # Skip if field is not a real mapped column
        if column_attrs is not None and field not in column_attrs:
            continue
        # if not hasattr(model, field):
        try:
            col = getattr(model, field)
        except AttributeError:
            continue

        # col = getattr(model, field)

        # Cast non-String columns to VARCHAR so ilike is always valid
        try:
            col_type = sa_inspect(model).mapper.column_attrs[field].columns[0].type
            if not isinstance(col_type, String):
                col = cast(col, String)
        except Exception:
            pass  # If introspection fails, attempt ilike as-is

        conditions.append(col.ilike(term))

    if conditions:
        query = query.where(or_(*conditions))
    return query

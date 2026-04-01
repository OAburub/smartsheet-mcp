"""
Lean response formatters for Smartsheet MCP.

Strategy:
- Strip all formatting, styling, timestamps, and permission metadata
- Return column names instead of IDs in cell data
- Skip null/empty cells (server-side via exclude=nonexistentCells + client-side filter)
- Return only fields useful for AI reasoning
"""


def build_col_index(columns) -> dict:
    """Return {col_id_str: col_title} from a list of Column objects."""
    return {str(col.id): col.title for col in columns}


def _cell_value(cell):
    """Extract the most useful value from a cell object."""
    val = getattr(cell, "value", None)
    # For contact-list cells, value is an email string — prefer that
    # display_value is often identical to value; skip to save tokens
    return val


def fmt_row(row, id_to_name: dict) -> dict:
    """Format a single row with humanized column-name keys."""
    cells = {}
    for cell in getattr(row, "cells", None) or []:
        col_name = id_to_name.get(str(cell.column_id), str(cell.column_id))
        val = _cell_value(cell)
        if val is not None:
            cells[col_name] = val

    result = {
        "id": str(row.id),
        "rowNumber": row.row_number,
    }
    parent = getattr(row, "parent_id", None)
    if parent:
        result["parentId"] = str(parent)
    if cells:
        result["cells"] = cells
    return result


def fmt_column_def(col) -> dict:
    """Lean column definition — drop width, format, validation, autoNumber."""
    d = {
        "id": str(col.id),
        "title": col.title,
        "type": getattr(col, "type", "TEXT_NUMBER"),
    }
    if getattr(col, "primary", False):
        d["primary"] = True
    opts = getattr(col, "options", None)
    if opts:
        d["options"] = list(opts)
    return d


def fmt_sheet(sheet) -> dict:
    """Full sheet response with humanized rows (no format/metadata junk)."""
    id_to_name = build_col_index(sheet.columns)
    return {
        "sheetId": str(sheet.id),
        "name": sheet.name,
        "version": sheet.version,
        "totalRowCount": getattr(sheet, "total_row_count", None),
        "columns": [fmt_column_def(c) for c in sheet.columns],
        "rows": [fmt_row(r, id_to_name) for r in getattr(sheet, "rows", None) or []],
    }


def fmt_sheet_summary(sheet) -> dict:
    """Schema + row count only — zero row/cell data."""
    return {
        "sheetId": str(sheet.id),
        "name": sheet.name,
        "version": sheet.version,
        "totalRowCount": getattr(sheet, "total_row_count", None),
        "columns": [fmt_column_def(c) for c in sheet.columns],
    }


def fmt_comment(comment) -> dict:
    """Lean comment format."""
    created_by = getattr(comment, "created_by", None)
    return {
        "id": str(comment.id),
        "text": getattr(comment, "text", ""),
        "author": getattr(created_by, "email", None) if created_by else None,
    }


def fmt_discussion(discussion) -> dict:
    """Lean discussion with comments."""
    comments = [
        fmt_comment(c)
        for c in getattr(discussion, "comments", None) or []
    ]
    return {
        "id": str(discussion.id),
        "title": getattr(discussion, "title", ""),
        "comments": comments,
    }


def fmt_workspace(ws) -> dict:
    """Lean workspace — name + sheet list (ids/names only)."""
    sheets = [
        {"id": str(s.id), "name": s.name}
        for s in getattr(ws, "sheets", None) or []
    ]
    folders = [
        {"id": str(f.id), "name": f.name}
        for f in getattr(ws, "folders", None) or []
    ]
    result = {"id": str(ws.id), "name": ws.name}
    if sheets:
        result["sheets"] = sheets
    if folders:
        result["folders"] = folders
    return result


def fmt_folder(folder) -> dict:
    """Lean folder contents."""
    items = []
    for s in getattr(folder, "sheets", None) or []:
        items.append({"type": "sheet", "id": str(s.id), "name": s.name})
    for f in getattr(folder, "folders", None) or []:
        items.append({"type": "folder", "id": str(f.id), "name": f.name})
    return {
        "id": str(folder.id),
        "name": folder.name,
        "items": items,
    }


def fmt_user(user) -> dict:
    """Lean user object."""
    first = getattr(user, "first_name", "") or ""
    last = getattr(user, "last_name", "") or ""
    return {
        "id": str(user.id),
        "email": getattr(user, "email", ""),
        "name": f"{first} {last}".strip(),
    }


def fmt_search_result(result) -> dict:
    """Lean search result entry."""
    context = getattr(result, "context_data", None) or []
    return {
        "objectId": str(result.object_id),
        "objectType": getattr(result, "object_type", ""),
        "objectName": getattr(result, "object_name", ""),
        "parentName": getattr(result, "parent_object_name", ""),
        "snippet": context[0] if context else "",
    }

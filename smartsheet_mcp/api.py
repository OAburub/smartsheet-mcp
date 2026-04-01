"""
Smartsheet SDK wrapper with async support and lean response formatting.

All public functions are async (using asyncio.to_thread for SDK blocking calls).
All IDs are accepted as strings and coerced to int internally where the SDK requires it.
Error responses always have {"error": "...message..."}.
Success responses always have {"success": True, "data": ...}.
"""

import asyncio
import os
import re

import smartsheet

from .formatters import (
    build_col_index,
    fmt_column_def,
    fmt_discussion,
    fmt_folder,
    fmt_row,
    fmt_search_result,
    fmt_sheet,
    fmt_sheet_summary,
    fmt_user,
    fmt_workspace,
)

_client: smartsheet.Smartsheet | None = None

# Fields we always ask the API to exclude for token savings
_DEFAULT_EXCLUDE = ["nonexistentCells", "format"]


# ── Client ────────────────────────────────────────────────────────────────────


def get_client() -> smartsheet.Smartsheet:
    """Return or create the Smartsheet client (lazy, module-level singleton)."""
    global _client
    if _client is None:
        api_key = os.environ.get("SMARTSHEET_API_KEY", "").strip()
        if not api_key or api_key.startswith("<"):
            raise RuntimeError(
                "SMARTSHEET_API_KEY is not configured.\n"
                "To get your personal access token:\n"
                "  1. Log in to Smartsheet\n"
                "  2. Click Account (top-right) → Personal Settings → API Access\n"
                "  3. Click 'Generate new access token' and copy the value\n"
                "  4. Set it in D:\\claude\\smartsheet-mcp\\.mcp.json under "
                "mcpServers.smartsheet.env.SMARTSHEET_API_KEY"
            )
        _client = smartsheet.Smartsheet(access_token=api_key)
        _client.errors_as_exceptions(True)
    return _client


def _err(e: Exception) -> dict:
    """Convert any exception to a friendly error dict."""
    msg = str(e)
    if "401" in msg or "Unauthorized" in msg or "authentication" in msg.lower():
        return {
            "error": (
                "Smartsheet API returned 401 Unauthorized — token invalid or revoked.\n"
                "To generate a new token: Smartsheet → Account → Personal Settings → "
                "API Access → Generate new access token\n"
                "Then update SMARTSHEET_API_KEY in "
                "D:\\claude\\smartsheet-mcp\\.mcp.json"
            )
        }
    if "403" in msg or "Forbidden" in msg:
        return {"error": f"Access denied (403): {msg[:300]}"}
    if "404" in msg or "Not Found" in msg:
        return {"error": f"Resource not found (404): {msg[:300]}"}
    if "429" in msg or "Rate limit" in msg.lower():
        return {"error": "Smartsheet rate limit exceeded. Please wait a moment and retry."}
    return {"error": f"Smartsheet API error: {msg[:500]}"}


def _id(value) -> int:
    """Coerce string, float, or int to int for SDK calls."""
    return int(str(value).strip().split(".")[0])


def _sheet_id_from_url(url: str) -> str:
    """Extract the sheet ID / permalink token from a Smartsheet URL."""
    match = re.search(r"/sheets/([^?/\s]+)", url)
    if not match:
        raise ValueError(f"Cannot extract sheet ID from URL: {url!r}")
    return match.group(1)


def _build_row_object(row_dict: dict) -> smartsheet.models.Row:
    """Convert a plain dict to a smartsheet Row model."""
    row = smartsheet.models.Row()

    if "id" in row_dict:
        row.id = _id(row_dict["id"])

    # Position flags (camelCase or snake_case accepted)
    if row_dict.get("toTop") or row_dict.get("to_top"):
        row.to_top = True
    elif row_dict.get("toBottom") or row_dict.get("to_bottom"):
        row.to_bottom = True

    # Parent for hierarchy
    parent = row_dict.get("parentId") or row_dict.get("parent_id")
    if parent:
        row.parent_id = _id(parent)

    sibling = row_dict.get("siblingId") or row_dict.get("sibling_id")
    if sibling:
        row.sibling_id = _id(sibling)

    # Cells
    cells = []
    for c in row_dict.get("cells") or []:
        cell = smartsheet.models.Cell()
        col_id = c.get("columnId") or c.get("column_id")
        if col_id is None:
            continue
        cell.column_id = _id(col_id)
        if "value" in c:
            cell.value = c["value"]
        if "formula" in c:
            cell.formula = c["formula"]
        cells.append(cell)

    if cells:
        row.cells = cells

    return row


# ── Reading ───────────────────────────────────────────────────────────────────


async def get_sheet(
    sheet_id: str,
    page_size: int = 100,
    page: int = 1,
    include: str | None = None,
) -> dict:
    """Get a sheet with humanized column names and lean formatting."""
    try:
        client = get_client()
        kwargs: dict = dict(exclude=_DEFAULT_EXCLUDE, page_size=page_size, page=page)
        if include:
            kwargs["include"] = include
        sheet = await asyncio.to_thread(client.Sheets.get_sheet, _id(sheet_id), **kwargs)
        return {"success": True, "data": fmt_sheet(sheet)}
    except Exception as e:
        return _err(e)


async def get_sheet_by_url(
    url: str,
    page_size: int = 100,
    page: int = 1,
) -> dict:
    """Get a sheet by its Smartsheet permalink URL."""
    try:
        token = _sheet_id_from_url(url)
        return await get_sheet(token, page_size=page_size, page=page)
    except ValueError as e:
        return {"error": str(e)}
    except Exception as e:
        return _err(e)


async def get_sheet_summary(sheet_id: str) -> dict:
    """Get column definitions + row count only — no row/cell data."""
    try:
        client = get_client()
        # page_size=1 to get column defs with minimal rows (then we discard them)
        sheet = await asyncio.to_thread(
            client.Sheets.get_sheet,
            _id(sheet_id),
            exclude=_DEFAULT_EXCLUDE,
            page_size=1,
            page=1,
        )
        return {"success": True, "data": fmt_sheet_summary(sheet)}
    except Exception as e:
        return _err(e)


async def get_row(sheet_id: str, row_id: str) -> dict:
    """Get a single row with humanized cell keys."""
    try:
        client = get_client()
        # Fetch columns first for humanization
        cols = await asyncio.to_thread(
            client.Sheets.get_columns, _id(sheet_id), include_all=True
        )
        id_to_name = build_col_index(cols.data)
        row = await asyncio.to_thread(
            client.Sheets.get_row, _id(sheet_id), _id(row_id),
            exclude=["format"],
        )
        return {"success": True, "data": fmt_row(row, id_to_name)}
    except Exception as e:
        return _err(e)


async def get_cell_history(
    sheet_id: str,
    row_id: str,
    column_id: str,
    page_size: int = 25,
    page: int = 1,
) -> dict:
    """Get the audit history for a specific cell."""
    try:
        client = get_client()
        response = await asyncio.to_thread(
            client.Sheets.get_cell_history,
            _id(sheet_id), _id(row_id), _id(column_id),
            page_size=page_size, page=page,
        )
        entries = []
        for h in response.data or []:
            modified_by = getattr(h, "modified_by", None)
            entries.append({
                "value": getattr(h, "value", None),
                "modifiedAt": str(getattr(h, "modified_at", "")),
                "modifiedBy": getattr(modified_by, "email", None) if modified_by else None,
            })
        return {"success": True, "data": entries}
    except Exception as e:
        return _err(e)


async def get_sheet_version(sheet_id: str) -> dict:
    """Get the current version number of a sheet."""
    try:
        client = get_client()
        response = await asyncio.to_thread(client.Sheets.get_sheet_version, _id(sheet_id))
        return {"success": True, "data": {"version": response.version}}
    except Exception as e:
        return _err(e)


async def get_sheet_location(sheet_id: str) -> dict:
    """Get the folder/workspace where a sheet is located."""
    try:
        client = get_client()
        sheet = await asyncio.to_thread(
            client.Sheets.get_sheet, _id(sheet_id),
            exclude=_DEFAULT_EXCLUDE, page_size=1, page=1,
        )
        workspace = getattr(sheet, "workspace", None)
        return {
            "success": True,
            "data": {
                "sheetId": str(sheet.id),
                "sheetName": sheet.name,
                "parentId": str(sheet.parent_id) if getattr(sheet, "parent_id", None) else None,
                "parentType": getattr(sheet, "parent_type", None),
                "workspaceId": str(workspace.id) if workspace else None,
                "workspaceName": getattr(workspace, "name", None) if workspace else None,
            },
        }
    except Exception as e:
        return _err(e)


async def get_column_map(sheet_id: str) -> dict:
    """Return {column_title: column_id} — call this before any write operation."""
    try:
        client = get_client()
        response = await asyncio.to_thread(
            client.Sheets.get_columns, _id(sheet_id), include_all=True
        )
        col_map = {col.title: str(col.id) for col in response.data}
        return {"success": True, "data": col_map}
    except Exception as e:
        return _err(e)


# ── Searching ─────────────────────────────────────────────────────────────────


async def search_sheets(query: str) -> dict:
    """Search across all sheets by name or content."""
    try:
        client = get_client()
        response = await asyncio.to_thread(client.Search.search, query=query)
        results = [
            fmt_search_result(r) for r in response.results or []
            if (r.object_type or "").lower() in ("sheet",)
        ]
        return {"success": True, "data": results}
    except Exception as e:
        return _err(e)


async def search_in_sheet(sheet_id: str, query: str) -> dict:
    """Search within a sheet; returns humanized matching rows."""
    try:
        client = get_client()

        # Step 1: get matching object IDs from search API
        response = await asyncio.to_thread(
            client.Search.search_sheet, _id(sheet_id), query=query
        )

        # Collect unique row IDs (rows matched directly or via cell match)
        seen: dict[int, bool] = {}
        for r in response.results or []:
            obj_type = (r.object_type or "").lower()
            if obj_type == "row":
                seen[r.object_id] = True
            elif obj_type == "cell":
                parent = getattr(r, "parent_object_id", None)
                if parent:
                    seen[int(parent)] = True

        row_ids = list(seen.keys())[:30]
        if not row_ids:
            return {"success": True, "data": [], "query": query}

        # Step 2: get column map for humanization
        cols = await asyncio.to_thread(
            client.Sheets.get_columns, _id(sheet_id), include_all=True
        )
        id_to_name = build_col_index(cols.data)

        # Step 3: fetch each matching row individually
        rows = []
        for rid in row_ids:
            try:
                row = await asyncio.to_thread(
                    client.Sheets.get_row, _id(sheet_id), rid, exclude=["format"]
                )
                rows.append(fmt_row(row, id_to_name))
            except Exception:
                pass

        return {"success": True, "data": rows, "query": query}
    except Exception as e:
        return _err(e)


async def search_in_sheet_by_url(url: str, query: str) -> dict:
    """Search within a sheet identified by its URL."""
    try:
        sid = _sheet_id_from_url(url)
        return await search_in_sheet(sid, query)
    except ValueError as e:
        return {"error": str(e)}
    except Exception as e:
        return _err(e)


async def _search_by_type(query: str, *object_types: str) -> dict:
    """Generic search filtered to specific object types."""
    try:
        client = get_client()
        response = await asyncio.to_thread(client.Search.search, query=query)
        types_lower = {t.lower() for t in object_types}
        results = [
            {
                "id": str(r.object_id),
                "name": getattr(r, "object_name", ""),
                "type": r.object_type,
                "parentName": getattr(r, "parent_object_name", ""),
            }
            for r in response.results or []
            if (r.object_type or "").lower() in types_lower
        ]
        return {"success": True, "data": results}
    except Exception as e:
        return _err(e)


async def search_folders(query: str) -> dict:
    return await _search_by_type(query, "folder")


async def search_workspaces(query: str) -> dict:
    return await _search_by_type(query, "workspace")


async def search_reports(query: str) -> dict:
    return await _search_by_type(query, "report")


async def search_dashboards(query: str) -> dict:
    return await _search_by_type(query, "sight", "dashboard")


# ── Writing ───────────────────────────────────────────────────────────────────


async def add_rows(sheet_id: str, rows: list) -> dict:
    """Add rows. Supports parentId for hierarchy (same as add_hierarchical_rows)."""
    try:
        client = get_client()
        row_objects = [_build_row_object(r) for r in rows]
        response = await asyncio.to_thread(
            client.Sheets.add_rows, _id(sheet_id), row_objects
        )
        added_ids = [str(r.id) for r in response.result or []]
        return {"success": True, "data": {"addedRowIds": added_ids}}
    except Exception as e:
        return _err(e)


async def add_hierarchical_rows(sheet_id: str, rows: list) -> dict:
    """Add rows with parent_id support for hierarchy (alias for add_rows)."""
    return await add_rows(sheet_id, rows)


async def update_rows(sheet_id: str, rows: list) -> dict:
    """Update existing rows by ID."""
    try:
        client = get_client()
        row_objects = [_build_row_object(r) for r in rows]
        response = await asyncio.to_thread(
            client.Sheets.update_rows, _id(sheet_id), row_objects
        )
        updated_ids = [str(r.id) for r in response.result or []]
        result: dict = {"updatedRowIds": updated_ids}
        if getattr(response, "version", None):
            result["newVersion"] = response.version
        return {"success": True, "data": result}
    except Exception as e:
        return _err(e)


async def move_rows_to_parent(
    sheet_id: str, row_ids: list, parent_id: str
) -> dict:
    """Re-parent existing rows by updating their parentId."""
    try:
        client = get_client()
        row_objects = []
        for rid in row_ids:
            row = smartsheet.models.Row()
            row.id = _id(rid)
            row.parent_id = _id(parent_id)
            row_objects.append(row)
        response = await asyncio.to_thread(
            client.Sheets.update_rows, _id(sheet_id), row_objects
        )
        moved_ids = [str(r.id) for r in response.result or []]
        return {"success": True, "data": {"movedRowIds": moved_ids}}
    except Exception as e:
        return _err(e)


def _build_column_objects(columns: list) -> list:
    """Convert column dicts to Column model objects."""
    cols = []
    for c in columns:
        col = smartsheet.models.Column()
        col.title = c.get("title", "")
        col.type = c.get("type", "TEXT_NUMBER")
        if c.get("primary"):
            col.primary = True
        if c.get("options"):
            col.options = list(c["options"])
        if c.get("index") is not None:
            col.index = int(c["index"])
        cols.append(col)
    return cols


async def create_sheet(
    name: str, columns: list, folder_id: str | None = None
) -> dict:
    """Create a sheet at home level or inside a folder."""
    try:
        client = get_client()
        sheet_spec = smartsheet.models.Sheet()
        sheet_spec.name = name
        sheet_spec.columns = _build_column_objects(columns)

        if folder_id:
            response = await asyncio.to_thread(
                client.Folders.create_sheet_in_folder, _id(folder_id), sheet_spec
            )
        else:
            response = await asyncio.to_thread(client.Home.create_sheet, sheet_spec)

        sheet = response.result
        return {
            "success": True,
            "data": {
                "sheetId": str(sheet.id),
                "name": sheet.name,
                "permalink": getattr(sheet, "permalink", None),
            },
        }
    except Exception as e:
        return _err(e)


async def create_sheet_in_workspace(
    workspace_id: str, name: str, columns: list
) -> dict:
    """Create a sheet inside a workspace with full column options (picklists, etc.)."""
    try:
        client = get_client()
        sheet_spec = smartsheet.models.Sheet()
        sheet_spec.name = name
        sheet_spec.columns = _build_column_objects(columns)
        response = await asyncio.to_thread(
            client.Workspaces.create_sheet_in_workspace, _id(workspace_id), sheet_spec
        )
        sheet = response.result
        return {
            "success": True,
            "data": {
                "sheetId": str(sheet.id),
                "name": sheet.name,
                "permalink": getattr(sheet, "permalink", None),
            },
        }
    except Exception as e:
        return _err(e)


async def copy_sheet(
    sheet_id: str,
    destination_name: str,
    destination_folder_id: str | None = None,
) -> dict:
    """Copy a sheet to a folder or home."""
    try:
        client = get_client()
        dest = smartsheet.models.ContainerDestination()
        if destination_folder_id:
            dest.destination_type = "folder"
            dest.destination_id = _id(destination_folder_id)
        else:
            dest.destination_type = "home"
        dest.new_name = destination_name
        response = await asyncio.to_thread(
            client.Sheets.copy_sheet, _id(sheet_id), dest
        )
        sheet = response.result
        return {"success": True, "data": {"sheetId": str(sheet.id), "name": sheet.name}}
    except Exception as e:
        return _err(e)


async def add_columns_with_options(sheet_id: str, columns: list) -> dict:
    """Add columns (including PICKLIST with options) to an existing sheet."""
    try:
        client = get_client()
        col_objects = _build_column_objects(columns)
        response = await asyncio.to_thread(
            client.Sheets.add_columns, _id(sheet_id), col_objects
        )
        added = [{"id": str(c.id), "title": c.title} for c in response.result or []]
        return {"success": True, "data": {"addedColumns": added}}
    except Exception as e:
        return _err(e)


# ── Workspaces & Folders ──────────────────────────────────────────────────────


async def get_workspaces() -> dict:
    try:
        client = get_client()
        response = await asyncio.to_thread(client.Workspaces.list_workspaces)
        workspaces = [
            {"id": str(ws.id), "name": ws.name}
            for ws in response.data or []
        ]
        return {"success": True, "data": workspaces}
    except Exception as e:
        return _err(e)


async def get_workspace(workspace_id: str) -> dict:
    try:
        client = get_client()
        ws = await asyncio.to_thread(
            client.Workspaces.get_workspace, _id(workspace_id)
        )
        return {"success": True, "data": fmt_workspace(ws)}
    except Exception as e:
        return _err(e)


async def create_workspace(name: str) -> dict:
    try:
        client = get_client()
        ws_spec = smartsheet.models.Workspace()
        ws_spec.name = name
        response = await asyncio.to_thread(client.Workspaces.create_workspace, ws_spec)
        ws = response.result
        return {"success": True, "data": {"workspaceId": str(ws.id), "name": ws.name}}
    except Exception as e:
        return _err(e)


async def get_folder(folder_id: str) -> dict:
    try:
        client = get_client()
        folder = await asyncio.to_thread(client.Folders.get_folder, _id(folder_id))
        return {"success": True, "data": fmt_folder(folder)}
    except Exception as e:
        return _err(e)


async def create_folder(parent_folder_id: str, folder_name: str) -> dict:
    try:
        client = get_client()
        folder_spec = smartsheet.models.Folder()
        folder_spec.name = folder_name
        response = await asyncio.to_thread(
            client.Folders.create_folder, _id(parent_folder_id), folder_spec
        )
        folder = response.result
        return {"success": True, "data": {"folderId": str(folder.id), "name": folder.name}}
    except Exception as e:
        return _err(e)


async def create_workspace_folder(workspace_id: str, folder_name: str) -> dict:
    try:
        client = get_client()
        folder_spec = smartsheet.models.Folder()
        folder_spec.name = folder_name
        response = await asyncio.to_thread(
            client.Workspaces.create_folder_in_workspace,
            _id(workspace_id), folder_spec,
        )
        folder = response.result
        return {"success": True, "data": {"folderId": str(folder.id), "name": folder.name}}
    except Exception as e:
        return _err(e)


# ── Discussions ───────────────────────────────────────────────────────────────


async def get_discussions_by_sheet_id(sheet_id: str) -> dict:
    try:
        client = get_client()
        response = await asyncio.to_thread(
            client.Sheets.get_all_discussions, _id(sheet_id), include_comments=True
        )
        discussions = [fmt_discussion(d) for d in response.data or []]
        return {"success": True, "data": discussions}
    except Exception as e:
        return _err(e)


async def get_discussions_by_row_id(sheet_id: str, row_id: str) -> dict:
    try:
        client = get_client()
        response = await asyncio.to_thread(
            client.Sheets.get_row_discussions,
            _id(sheet_id), _id(row_id), include_comments=True,
        )
        discussions = [fmt_discussion(d) for d in response.data or []]
        return {"success": True, "data": discussions}
    except Exception as e:
        return _err(e)


async def create_sheet_discussion(sheet_id: str, comment_text: str) -> dict:
    try:
        client = get_client()
        discussion = smartsheet.models.Discussion()
        discussion.comment = smartsheet.models.Comment({"text": comment_text})
        response = await asyncio.to_thread(
            client.Sheets.create_discussion_on_sheet, _id(sheet_id), discussion
        )
        d = response.result
        return {"success": True, "data": {"discussionId": str(d.id)}}
    except Exception as e:
        return _err(e)


async def create_row_discussion(
    sheet_id: str, row_id: str, comment_text: str
) -> dict:
    try:
        client = get_client()
        discussion = smartsheet.models.Discussion()
        discussion.comment = smartsheet.models.Comment({"text": comment_text})
        response = await asyncio.to_thread(
            client.Sheets.create_discussion_on_row,
            _id(sheet_id), _id(row_id), discussion,
        )
        d = response.result
        return {"success": True, "data": {"discussionId": str(d.id)}}
    except Exception as e:
        return _err(e)


# ── Users ─────────────────────────────────────────────────────────────────────


async def get_current_user() -> dict:
    try:
        client = get_client()
        user = await asyncio.to_thread(client.Users.get_current_user)
        return {"success": True, "data": fmt_user(user)}
    except Exception as e:
        return _err(e)


async def get_user(user_id: str) -> dict:
    try:
        client = get_client()
        user = await asyncio.to_thread(client.Users.get_user, _id(user_id))
        return {"success": True, "data": fmt_user(user)}
    except Exception as e:
        return _err(e)


async def list_users() -> dict:
    try:
        client = get_client()
        response = await asyncio.to_thread(client.Users.list_users)
        users = [fmt_user(u) for u in response.data or []]
        return {"success": True, "data": users}
    except Exception as e:
        return _err(e)


async def what_am_i_assigned_to(sheet_id: str) -> dict:
    """Return rows in sheet where the current user is assigned (any CONTACT_LIST column)."""
    try:
        client = get_client()

        # Get current user email
        current_user = await asyncio.to_thread(client.Users.get_current_user)
        my_email = (getattr(current_user, "email", "") or "").lower().strip()

        # Get the full sheet
        sheet = await asyncio.to_thread(
            client.Sheets.get_sheet, _id(sheet_id),
            exclude=_DEFAULT_EXCLUDE,
        )

        # Identify CONTACT_LIST column IDs
        contact_col_ids = {
            str(c.id)
            for c in sheet.columns
            if getattr(c, "type", "") in ("CONTACT_LIST", "MULTI_CONTACT_LIST")
        }

        id_to_name = build_col_index(sheet.columns)

        assigned = []
        for row in sheet.rows or []:
            for cell in row.cells or []:
                if str(cell.column_id) not in contact_col_ids:
                    continue
                val = str(getattr(cell, "value", "") or "").lower().strip()
                if my_email and my_email in val:
                    assigned.append(fmt_row(row, id_to_name))
                    break  # row matched, move to next

        return {"success": True, "data": assigned, "myEmail": my_email}
    except Exception as e:
        return _err(e)


async def what_am_i_assigned_to_by_url(url: str) -> dict:
    """Same as what_am_i_assigned_to but accepts a sheet URL."""
    try:
        sid = _sheet_id_from_url(url)
        return await what_am_i_assigned_to(sid)
    except ValueError as e:
        return {"error": str(e)}
    except Exception as e:
        return _err(e)


# ── Other ─────────────────────────────────────────────────────────────────────


async def create_update_request(
    sheet_id: str,
    send_to: list,
    row_ids: list | None = None,
    message: str | None = None,
    subject: str | None = None,
    cc_me: bool = False,
) -> dict:
    """Send an update request to recipients via email."""
    try:
        client = get_client()
        update_req = smartsheet.models.UpdateRequest()
        update_req.send_to = [
            smartsheet.models.Recipient({"email": e}) for e in send_to
        ]
        if subject:
            update_req.subject = subject
        if message:
            update_req.message = message
        if row_ids:
            update_req.row_ids = [_id(r) for r in row_ids]
        update_req.cc_me = cc_me
        response = await asyncio.to_thread(
            client.Sheets.send_update_request, _id(sheet_id), update_req
        )
        req = response.result
        return {"success": True, "data": {"requestId": str(req.id)}}
    except Exception as e:
        return _err(e)

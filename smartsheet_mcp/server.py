"""
Smartsheet MCP Server — 39 tools, token-efficient responses.

All tools accept string IDs (no int/string inconsistency).
Responses are humanized: column names instead of IDs, no format strings,
no empty cells, no API metadata noise.
"""

import asyncio
import json
import os
import sys

from mcp.server import NotificationOptions, Server
from mcp.server.models import InitializationOptions
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

from . import api

server = Server("smartsheet-mcp")

# ── Tool definitions ──────────────────────────────────────────────────────────

_S = {"type": "string"}
_N = {"type": "number"}
_B = {"type": "boolean"}
_A = {"type": "array"}
_O = {"type": "object"}


def _prop(desc: str, typ: dict = _S) -> dict:
    return {**typ, "description": desc}


_COLUMN_SCHEMA = {
    "type": "object",
    "properties": {
        "title": _prop("Column title"),
        "type": _prop(
            "Column type: TEXT_NUMBER, PICKLIST, DATE, CONTACT_LIST, CHECKBOX, etc."
        ),
        "primary": _prop("Set true for primary column", _B),
        "options": {**_A, "description": "Picklist option strings", "items": _S},
    },
    "required": ["title", "type"],
}

_CELL_SCHEMA = {
    "type": "object",
    "properties": {
        "columnId": _prop("Column ID (string)"),
        "value": {"description": "Cell value (string, number, bool, or null)"},
        "formula": _prop("Cell formula string (optional)"),
    },
    "required": ["columnId"],
}

_ROW_WRITE_SCHEMA = {
    "type": "object",
    "properties": {
        "id": _prop("Row ID — required for update_rows, omit for add_rows"),
        "toTop": _prop("Insert at top of sheet", _B),
        "toBottom": _prop("Insert at bottom of sheet", _B),
        "parentId": _prop("Parent row ID — sets this row as a child (hierarchy)"),
        "siblingId": _prop("Insert immediately after this sibling row ID"),
        "cells": {**_A, "description": "Cells to set", "items": _CELL_SCHEMA},
    },
}


@server.list_tools()
async def handle_list_tools() -> list[Tool]:
    return [
        # ── Reading ────────────────────────────────────────────────────────
        Tool(
            name="get_sheet",
            description=(
                "Get a sheet with humanized rows (column names as keys, no format strings, "
                "empty cells omitted). Paginates at 100 rows by default — use pageSize/page "
                "for larger sheets. All IDs in response are strings."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "sheetId": _prop("Sheet ID (string)"),
                    "pageSize": _prop("Rows per page (default: 100)", _N),
                    "page": _prop("Page number, 1-based (default: 1)", _N),
                    "include": _prop(
                        "Optional comma-separated extras, e.g. 'attachments,discussions'"
                    ),
                },
                "required": ["sheetId"],
            },
        ),
        Tool(
            name="get_sheet_summary",
            description=(
                "Get column definitions + row count ONLY — no row or cell data. "
                "Use this to understand a sheet's structure before reading/writing."
            ),
            inputSchema={
                "type": "object",
                "properties": {"sheetId": _prop("Sheet ID (string)")},
                "required": ["sheetId"],
            },
        ),
        Tool(
            name="get_sheet_by_url",
            description="Get a sheet by its Smartsheet permalink URL.",
            inputSchema={
                "type": "object",
                "properties": {
                    "url": _prop("Smartsheet URL, e.g. https://app.smartsheet.com/sheets/abc123"),
                    "pageSize": _prop("Rows per page (default: 100)", _N),
                    "page": _prop("Page number (default: 1)", _N),
                },
                "required": ["url"],
            },
        ),
        Tool(
            name="get_row",
            description="Get a single row with humanized cell keys.",
            inputSchema={
                "type": "object",
                "properties": {
                    "sheetId": _prop("Sheet ID (string)"),
                    "rowId": _prop("Row ID (string)"),
                },
                "required": ["sheetId", "rowId"],
            },
        ),
        Tool(
            name="get_cell_history",
            description="Get the audit history for a specific cell.",
            inputSchema={
                "type": "object",
                "properties": {
                    "sheetId": _prop("Sheet ID"),
                    "rowId": _prop("Row ID"),
                    "columnId": _prop("Column ID"),
                    "pageSize": _prop("Entries per page (default: 25)", _N),
                    "page": _prop("Page number (default: 1)", _N),
                },
                "required": ["sheetId", "rowId", "columnId"],
            },
        ),
        Tool(
            name="get_sheet_version",
            description="Get the current version number of a sheet. Use to detect changes.",
            inputSchema={
                "type": "object",
                "properties": {"sheetId": _prop("Sheet ID")},
                "required": ["sheetId"],
            },
        ),
        Tool(
            name="get_sheet_location",
            description="Get the folder/workspace where a sheet is stored.",
            inputSchema={
                "type": "object",
                "properties": {"sheetId": _prop("Sheet ID")},
                "required": ["sheetId"],
            },
        ),
        Tool(
            name="get_column_map",
            description=(
                "Returns {columnTitle: columnId} for a sheet. "
                "ALWAYS call this before any write operation — you need column IDs."
            ),
            inputSchema={
                "type": "object",
                "properties": {"sheetId": _prop("Sheet ID (string or int)")},
                "required": ["sheetId"],
            },
        ),
        # ── Searching ──────────────────────────────────────────────────────
        Tool(
            name="search_sheets",
            description="Search for sheets across your account by name or cell content.",
            inputSchema={
                "type": "object",
                "properties": {"query": _prop("Search query")},
                "required": ["query"],
            },
        ),
        Tool(
            name="search_in_sheet",
            description=(
                "Search within a sheet. Returns humanized rows that match the query. "
                "More efficient than get_sheet when you only need specific rows."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "sheetId": _prop("Sheet ID"),
                    "query": _prop("Search query (supports Arabic)"),
                },
                "required": ["sheetId", "query"],
            },
        ),
        Tool(
            name="search_in_sheet_by_url",
            description="Search within a sheet identified by URL.",
            inputSchema={
                "type": "object",
                "properties": {
                    "url": _prop("Smartsheet URL"),
                    "query": _prop("Search query"),
                },
                "required": ["url", "query"],
            },
        ),
        Tool(
            name="search_folders",
            description="Find folders by name.",
            inputSchema={
                "type": "object",
                "properties": {"query": _prop("Folder name to search")},
                "required": ["query"],
            },
        ),
        Tool(
            name="search_workspaces",
            description="Find workspaces by name.",
            inputSchema={
                "type": "object",
                "properties": {"query": _prop("Workspace name to search")},
                "required": ["query"],
            },
        ),
        Tool(
            name="search_reports",
            description="Find reports by name.",
            inputSchema={
                "type": "object",
                "properties": {"query": _prop("Report name to search")},
                "required": ["query"],
            },
        ),
        Tool(
            name="search_dashboards",
            description="Find dashboards (sights) by name.",
            inputSchema={
                "type": "object",
                "properties": {"query": _prop("Dashboard name to search")},
                "required": ["query"],
            },
        ),
        # ── Writing ────────────────────────────────────────────────────────
        Tool(
            name="create_sheet",
            description=(
                "Create a new sheet at home level or in a folder. "
                "Use create_sheet_in_workspace to create inside a workspace."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "name": _prop("Sheet name"),
                    "columns": {
                        **_A,
                        "description": "Column definitions",
                        "items": _COLUMN_SCHEMA,
                    },
                    "folderId": _prop("Folder ID (optional — omit for home)"),
                },
                "required": ["name", "columns"],
            },
        ),
        Tool(
            name="create_sheet_in_workspace",
            description=(
                "Create a sheet inside a workspace with full column support "
                "(PICKLIST with options, CONTACT_LIST, DATE, etc.). "
                "Prefer this over create_sheet for workspace projects."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "workspaceId": _prop("Workspace ID (string or int)"),
                    "name": _prop("Sheet name"),
                    "columns": {
                        **_A,
                        "description": "Column definitions",
                        "items": _COLUMN_SCHEMA,
                    },
                },
                "required": ["workspaceId", "name", "columns"],
            },
        ),
        Tool(
            name="copy_sheet",
            description="Duplicate a sheet to a folder or home.",
            inputSchema={
                "type": "object",
                "properties": {
                    "sheetId": _prop("Sheet ID to copy"),
                    "destinationName": _prop("Name for the new copy"),
                    "destinationFolderId": _prop("Folder ID (optional — omit for home)"),
                },
                "required": ["sheetId", "destinationName"],
            },
        ),
        Tool(
            name="add_rows",
            description=(
                "Add rows to a sheet. Supports parentId for hierarchy. "
                "Max 500 rows per call. All IDs are strings."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "sheetId": _prop("Sheet ID"),
                    "rows": {
                        **_A,
                        "description": "Row objects to add",
                        "items": _ROW_WRITE_SCHEMA,
                    },
                },
                "required": ["sheetId", "rows"],
            },
        ),
        Tool(
            name="add_hierarchical_rows",
            description=(
                "Add rows with parent_id support for 3-level hierarchy "
                "(Course → Unit → Element). Alias for add_rows — both support parentId. "
                "Use parent_id (snake_case) or parentId (camelCase) — both accepted."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "sheet_id": _prop("Sheet ID (string or int)"),
                    "rows": {
                        **_A,
                        "description": "Row objects. Each may include parent_id.",
                        "items": _ROW_WRITE_SCHEMA,
                    },
                },
                "required": ["sheet_id", "rows"],
            },
        ),
        Tool(
            name="update_rows",
            description=(
                "Update existing rows. Each row must include id. "
                "Only cells listed are updated — others are untouched."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "sheetId": _prop("Sheet ID"),
                    "rows": {
                        **_A,
                        "description": "Rows to update (each must have id + cells)",
                        "items": _ROW_WRITE_SCHEMA,
                    },
                },
                "required": ["sheetId", "rows"],
            },
        ),
        Tool(
            name="move_rows_to_parent",
            description="Reorganize rows by setting a new parentId (makes them children).",
            inputSchema={
                "type": "object",
                "properties": {
                    "sheet_id": _prop("Sheet ID (string or int)"),
                    "row_ids": {
                        **_A,
                        "description": "Row IDs to move",
                        "items": _S,
                    },
                    "parent_id": _prop("New parent row ID"),
                },
                "required": ["sheet_id", "row_ids", "parent_id"],
            },
        ),
        # ── Columns ────────────────────────────────────────────────────────
        Tool(
            name="add_columns_with_options",
            description="Add columns (including PICKLIST with options) to an existing sheet.",
            inputSchema={
                "type": "object",
                "properties": {
                    "sheet_id": _prop("Sheet ID (string or int)"),
                    "columns": {
                        **_A,
                        "description": "Column definitions to add",
                        "items": _COLUMN_SCHEMA,
                    },
                },
                "required": ["sheet_id", "columns"],
            },
        ),
        # ── Workspaces & Folders ───────────────────────────────────────────
        Tool(
            name="get_workspaces",
            description="List all workspaces accessible to the authenticated user.",
            inputSchema={"type": "object", "properties": {}},
        ),
        Tool(
            name="get_workspace",
            description="Get workspace contents (sheets and folders).",
            inputSchema={
                "type": "object",
                "properties": {"workspaceId": _prop("Workspace ID")},
                "required": ["workspaceId"],
            },
        ),
        Tool(
            name="create_workspace",
            description="Create a new workspace.",
            inputSchema={
                "type": "object",
                "properties": {"workspaceName": _prop("Workspace name")},
                "required": ["workspaceName"],
            },
        ),
        Tool(
            name="get_folder",
            description="Get folder contents (sheets, sub-folders).",
            inputSchema={
                "type": "object",
                "properties": {"folderId": _prop("Folder ID")},
                "required": ["folderId"],
            },
        ),
        Tool(
            name="create_folder",
            description="Create a sub-folder inside an existing folder.",
            inputSchema={
                "type": "object",
                "properties": {
                    "folderId": _prop("Parent folder ID"),
                    "folderName": _prop("New folder name"),
                },
                "required": ["folderId", "folderName"],
            },
        ),
        Tool(
            name="create_workspace_folder",
            description="Create a folder directly inside a workspace.",
            inputSchema={
                "type": "object",
                "properties": {
                    "workspaceId": _prop("Workspace ID"),
                    "folderName": _prop("New folder name"),
                },
                "required": ["workspaceId", "folderName"],
            },
        ),
        # ── Discussions ────────────────────────────────────────────────────
        Tool(
            name="get_discussions_by_sheet_id",
            description="List all discussions on a sheet.",
            inputSchema={
                "type": "object",
                "properties": {"sheetId": _prop("Sheet ID")},
                "required": ["sheetId"],
            },
        ),
        Tool(
            name="get_discussions_by_row_id",
            description="List discussions on a specific row.",
            inputSchema={
                "type": "object",
                "properties": {
                    "sheetId": _prop("Sheet ID"),
                    "rowId": _prop("Row ID"),
                },
                "required": ["sheetId", "rowId"],
            },
        ),
        Tool(
            name="create_sheet_discussion",
            description="Add a comment/discussion to a sheet.",
            inputSchema={
                "type": "object",
                "properties": {
                    "sheetId": _prop("Sheet ID"),
                    "commentText": _prop("Discussion text"),
                },
                "required": ["sheetId", "commentText"],
            },
        ),
        Tool(
            name="create_row_discussion",
            description="Add a comment/discussion to a specific row.",
            inputSchema={
                "type": "object",
                "properties": {
                    "sheetId": _prop("Sheet ID"),
                    "rowId": _prop("Row ID"),
                    "commentText": _prop("Discussion text"),
                },
                "required": ["sheetId", "rowId", "commentText"],
            },
        ),
        # ── Users ──────────────────────────────────────────────────────────
        Tool(
            name="get_current_user",
            description="Get the authenticated user's id, email, and name.",
            inputSchema={"type": "object", "properties": {}},
        ),
        Tool(
            name="get_user",
            description="Get a user by their Smartsheet user ID.",
            inputSchema={
                "type": "object",
                "properties": {"userId": _prop("User ID")},
                "required": ["userId"],
            },
        ),
        Tool(
            name="list_users",
            description="List all users in the organization.",
            inputSchema={"type": "object", "properties": {}},
        ),
        Tool(
            name="what_am_i_assigned_to_by_sheet_id",
            description=(
                "Find rows in a sheet where the current user is assigned "
                "(any CONTACT_LIST column contains the current user's email). "
                "Returns humanized rows."
            ),
            inputSchema={
                "type": "object",
                "properties": {"sheetId": _prop("Sheet ID")},
                "required": ["sheetId"],
            },
        ),
        Tool(
            name="what_am_i_assigned_to_by_sheet_url",
            description="Same as what_am_i_assigned_to_by_sheet_id but takes a URL.",
            inputSchema={
                "type": "object",
                "properties": {"url": _prop("Smartsheet URL")},
                "required": ["url"],
            },
        ),
        # ── Other ──────────────────────────────────────────────────────────
        Tool(
            name="create_update_request",
            description="Send an email update request for specific rows to one or more recipients.",
            inputSchema={
                "type": "object",
                "properties": {
                    "sheetId": _prop("Sheet ID"),
                    "sendTo": {
                        **_A,
                        "description": "List of email addresses",
                        "items": _S,
                    },
                    "rowIds": {
                        **_A,
                        "description": "Specific row IDs (optional — omit for all rows)",
                        "items": _S,
                    },
                    "message": _prop("Email message body (optional)"),
                    "subject": _prop("Email subject (optional)"),
                    "ccMe": _prop("CC the sender (default: false)", _B),
                },
                "required": ["sheetId", "sendTo"],
            },
        ),
    ]


# ── Tool dispatcher ───────────────────────────────────────────────────────────


@server.call_tool()
async def handle_call_tool(name: str, arguments: dict) -> list[TextContent]:
    a = arguments  # shorthand

    match name:
        # Reading
        case "get_sheet":
            result = await api.get_sheet(
                a["sheetId"],
                page_size=int(a.get("pageSize", 100)),
                page=int(a.get("page", 1)),
                include=a.get("include"),
            )
        case "get_sheet_summary":
            result = await api.get_sheet_summary(a["sheetId"])
        case "get_sheet_by_url":
            result = await api.get_sheet_by_url(
                a["url"],
                page_size=int(a.get("pageSize", 100)),
                page=int(a.get("page", 1)),
            )
        case "get_row":
            result = await api.get_row(a["sheetId"], a["rowId"])
        case "get_cell_history":
            result = await api.get_cell_history(
                a["sheetId"], a["rowId"], a["columnId"],
                page_size=int(a.get("pageSize", 25)),
                page=int(a.get("page", 1)),
            )
        case "get_sheet_version":
            result = await api.get_sheet_version(a["sheetId"])
        case "get_sheet_location":
            result = await api.get_sheet_location(a["sheetId"])
        case "get_column_map":
            result = await api.get_column_map(a["sheetId"])

        # Searching
        case "search_sheets":
            result = await api.search_sheets(a["query"])
        case "search_in_sheet":
            result = await api.search_in_sheet(a["sheetId"], a["query"])
        case "search_in_sheet_by_url":
            result = await api.search_in_sheet_by_url(a["url"], a["query"])
        case "search_folders":
            result = await api.search_folders(a["query"])
        case "search_workspaces":
            result = await api.search_workspaces(a["query"])
        case "search_reports":
            result = await api.search_reports(a["query"])
        case "search_dashboards":
            result = await api.search_dashboards(a["query"])

        # Writing
        case "create_sheet":
            result = await api.create_sheet(
                a["name"], a["columns"], folder_id=a.get("folderId")
            )
        case "create_sheet_in_workspace":
            result = await api.create_sheet_in_workspace(
                a["workspaceId"], a["name"], a["columns"]
            )
        case "copy_sheet":
            result = await api.copy_sheet(
                a["sheetId"], a["destinationName"],
                destination_folder_id=a.get("destinationFolderId"),
            )
        case "add_rows":
            result = await api.add_rows(a["sheetId"], a["rows"])
        case "add_hierarchical_rows":
            result = await api.add_hierarchical_rows(
                a.get("sheet_id") or a.get("sheetId"), a["rows"]
            )
        case "update_rows":
            result = await api.update_rows(a["sheetId"], a["rows"])
        case "move_rows_to_parent":
            result = await api.move_rows_to_parent(
                a.get("sheet_id") or a.get("sheetId"),
                a["row_ids"],
                a["parent_id"],
            )

        # Columns
        case "add_columns_with_options":
            result = await api.add_columns_with_options(
                a.get("sheet_id") or a.get("sheetId"), a["columns"]
            )

        # Workspaces & Folders
        case "get_workspaces":
            result = await api.get_workspaces()
        case "get_workspace":
            result = await api.get_workspace(a["workspaceId"])
        case "create_workspace":
            result = await api.create_workspace(a["workspaceName"])
        case "get_folder":
            result = await api.get_folder(a["folderId"])
        case "create_folder":
            result = await api.create_folder(a["folderId"], a["folderName"])
        case "create_workspace_folder":
            result = await api.create_workspace_folder(
                a["workspaceId"], a["folderName"]
            )

        # Discussions
        case "get_discussions_by_sheet_id":
            result = await api.get_discussions_by_sheet_id(a["sheetId"])
        case "get_discussions_by_row_id":
            result = await api.get_discussions_by_row_id(a["sheetId"], a["rowId"])
        case "create_sheet_discussion":
            result = await api.create_sheet_discussion(a["sheetId"], a["commentText"])
        case "create_row_discussion":
            result = await api.create_row_discussion(
                a["sheetId"], a["rowId"], a["commentText"]
            )

        # Users
        case "get_current_user":
            result = await api.get_current_user()
        case "get_user":
            result = await api.get_user(a["userId"])
        case "list_users":
            result = await api.list_users()
        case "what_am_i_assigned_to_by_sheet_id":
            result = await api.what_am_i_assigned_to(a["sheetId"])
        case "what_am_i_assigned_to_by_sheet_url":
            result = await api.what_am_i_assigned_to_by_url(a["url"])

        # Other
        case "create_update_request":
            result = await api.create_update_request(
                a["sheetId"],
                a["sendTo"],
                row_ids=a.get("rowIds"),
                message=a.get("message"),
                subject=a.get("subject"),
                cc_me=bool(a.get("ccMe", False)),
            )

        case _:
            result = {"error": f"Unknown tool: {name!r}"}

    return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]


# ── Entry point ───────────────────────────────────────────────────────────────


async def main():
    # Validate API key at startup so errors surface immediately
    try:
        api.get_client()
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        # Don't exit — client can be configured after restart;
        # tools will return actionable error messages until key is set.

    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="smartsheet-mcp",
                server_version="1.0.0",
                capabilities=server.get_capabilities(
                    notification_options=NotificationOptions(),
                    experimental_capabilities={},
                ),
            ),
        )

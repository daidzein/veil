"""PowerShell-friendly CLI for veil."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from . import __version__
from .adapters.docx_adapter import mask_docx_file, unmask_docx_file
from .adapters.excel_adapter import mask_csv_file, mask_xlsx_file, unmask_csv_file, unmask_xlsx_file
from .adapters.pdf_adapter import mask_pdf_to_markdown, mask_pdf_visual_redact
from .adapters.text_adapter import mask_text_file, unmask_text_file
from .clipboard import read_clipboard, write_clipboard
from .config import add_entity, get_active_session_id, load_entities, set_active_session_id
from .engine import MaskEngine, MaskResult
from .vault import Vault, list_sessions, purge_session

console = Console()


def _resolve_session(session_arg: str | None) -> str:
    return session_arg.strip() if session_arg else get_active_session_id()


def _print_result_summary(title: str, result: MaskResult, mode: str = "mask") -> None:
    table = Table(title=title, show_lines=False)
    table.add_column("Category", style="cyan", no_wrap=True)
    table.add_column("From" if mode == "mask" else "Token", style="yellow")
    table.add_column("To" if mode == "mask" else "Restored", style="green")
    table.add_column("Count", justify="right", style="magenta")

    for rec in result.replacements:
        table.add_row(rec.category, rec.original, rec.token, str(rec.count))

    if result.replacements:
        console.print(table)
    else:
        console.print(f"[dim]{title}: no entity/regex replacements matched.[/dim]")

    action_word = "Scaled" if mode == "mask" else "Unscaled"
    console.print(
        f"[bold]{action_word} prices:[/bold] {result.scaled_count}  |  "
        f"[bold]Session scale factor (k):[/bold] {result.scale_factor:.6f}"
    )


def _cmd_clip(args: argparse.Namespace) -> int:
    sid = _resolve_session(args.session)
    vault = Vault.load(sid, create_if_missing=True)
    engine = MaskEngine(vault)

    raw = read_clipboard()
    if not raw.strip():
        console.print("[yellow]Clipboard is empty.[/yellow]")
        return 1

    result = engine.mask_text(raw, scale=not args.no_scale)
    _print_result_summary(f"Clipboard Mask (session: {sid})", result, mode="mask")

    if args.preview:
        console.print(Panel(result.text, title="Preview (clipboard unchanged)", border_style="cyan"))
        return 0

    vault.save()
    write_clipboard(result.text)
    console.print("[green]Masked text copied to clipboard.[/green]")
    return 0


def _cmd_unclip(args: argparse.Namespace) -> int:
    sid = _resolve_session(args.session)
    vault = Vault.load(sid, create_if_missing=False)
    engine = MaskEngine(vault)

    raw = read_clipboard()
    if not raw.strip():
        console.print("[yellow]Clipboard is empty.[/yellow]")
        return 1

    result = engine.unmask_text(raw, unscale=not args.no_unscale)
    _print_result_summary(f"Clipboard Unmask (session: {sid})", result, mode="unmask")

    if args.preview:
        console.print(Panel(result.text, title="Preview (clipboard unchanged)", border_style="green"))
        return 0

    write_clipboard(result.text)
    console.print("[green]Restored text copied to clipboard.[/green]")
    return 0


def _default_output_path(input_path: Path, suffix_tag: str, force_ext: str | None = None) -> Path:
    ext = force_ext if force_ext is not None else input_path.suffix
    return input_path.with_name(f"{input_path.stem}_{suffix_tag}{ext}")


def _cmd_mask(args: argparse.Namespace) -> int:
    input_path = Path(args.path).expanduser().resolve()
    if not input_path.exists():
        console.print(f"[red]File not found:[/red] {input_path}")
        return 1

    sid = _resolve_session(args.session)
    vault = Vault.load(sid, create_if_missing=True)
    engine = MaskEngine(vault)
    ext = input_path.suffix.lower()
    scale_cols = [c.strip() for c in (args.scale_cols or "").split(",") if c.strip()]

    if ext == ".pdf":
        force_ext = ".pdf" if args.pdf_redact else ".md"
        output_path = Path(args.output).expanduser().resolve() if args.output else _default_output_path(input_path, "masked", force_ext)
        if args.pdf_redact:
            result = mask_pdf_visual_redact(input_path, output_path, engine, scale=not args.no_scale, preview=args.preview)
        else:
            result = mask_pdf_to_markdown(input_path, output_path, engine, scale=not args.no_scale, preview=args.preview)
    else:
        output_path = Path(args.output).expanduser().resolve() if args.output else _default_output_path(input_path, "masked")
        if ext in {".txt", ".md"}:
            result = mask_text_file(input_path, output_path, engine, scale=not args.no_scale, preview=args.preview)
        elif ext == ".xlsx":
            result = mask_xlsx_file(
                input_path,
                output_path,
                engine,
                scale=not args.no_scale,
                header_row=args.header_row,
                extra_scale_cols=scale_cols,
                preview=args.preview,
            )
        elif ext == ".csv":
            result = mask_csv_file(
                input_path,
                output_path,
                engine,
                scale=not args.no_scale,
                header_row=args.header_row,
                extra_scale_cols=scale_cols,
                preview=args.preview,
            )
        elif ext == ".docx":
            result = mask_docx_file(input_path, output_path, engine, scale=not args.no_scale, preview=args.preview)
        else:
            console.print(f"[red]Unsupported file type:[/red] {ext}")
            return 1

    _print_result_summary(f"Mask {input_path.name} (session: {sid})", result, mode="mask")
    if args.preview:
        console.print("[cyan]Preview mode: no output file or vault changes were written.[/cyan]")
        return 0

    vault.save()
    console.print(f"[green]Saved masked file:[/green] {output_path}")
    return 0


def _cmd_unmask(args: argparse.Namespace) -> int:
    input_path = Path(args.path).expanduser().resolve()
    if not input_path.exists():
        console.print(f"[red]File not found:[/red] {input_path}")
        return 1

    sid = _resolve_session(args.session)
    vault = Vault.load(sid, create_if_missing=False)
    engine = MaskEngine(vault)
    ext = input_path.suffix.lower()
    scale_cols = [c.strip() for c in (args.scale_cols or "").split(",") if c.strip()]
    output_path = Path(args.output).expanduser().resolve() if args.output else _default_output_path(input_path, "unmasked")

    if ext in {".txt", ".md"}:
        result = unmask_text_file(input_path, output_path, engine, unscale=not args.no_unscale, preview=args.preview)
    elif ext == ".xlsx":
        result = unmask_xlsx_file(
            input_path,
            output_path,
            engine,
            unscale=not args.no_unscale,
            header_row=args.header_row,
            extra_scale_cols=scale_cols,
            preview=args.preview,
        )
    elif ext == ".csv":
        result = unmask_csv_file(
            input_path,
            output_path,
            engine,
            unscale=not args.no_unscale,
            header_row=args.header_row,
            extra_scale_cols=scale_cols,
            preview=args.preview,
        )
    elif ext == ".docx":
        result = unmask_docx_file(input_path, output_path, engine, unscale=not args.no_unscale, preview=args.preview)
    else:
        console.print(f"[red]Unsupported file type for unmasking:[/red] {ext}")
        return 1

    _print_result_summary(f"Unmask {input_path.name} (session: {sid})", result, mode="unmask")
    if args.preview:
        console.print("[cyan]Preview mode: no output file was written.[/cyan]")
        return 0

    console.print(f"[green]Saved restored file:[/green] {output_path}")
    return 0


def _cmd_session(args: argparse.Namespace) -> int:
    action = args.session_action
    if action == "new":
        vault = Vault.load(args.name, create_if_missing=True)
        set_active_session_id(vault.session_id)
        console.print(
            f"[green]Active session set to:[/green] {vault.session_id} "
            f"(scale factor k = {vault.scale_factor:.6f})"
        )
        return 0

    if action == "use":
        vault = Vault.load(args.name, create_if_missing=False)
        set_active_session_id(vault.session_id)
        console.print(f"[green]Switched active session to:[/green] {vault.session_id}")
        return 0

    if action == "list":
        active = get_active_session_id()
        sessions = list_sessions()
        table = Table(title="Local Veil Sessions")
        table.add_column("Session", style="cyan")
        table.add_column("Active", justify="center")
        table.add_column("Tokens", justify="right")
        table.add_column("Scale Factor (k)", justify="right")
        table.add_column("Created", style="dim")
        for s in sessions:
            table.add_row(
                s.session_id,
                "*" if s.session_id == active else "",
                str(len(s.reverse)),
                f"{s.scale_factor:.6f}",
                s.created_at,
            )
        console.print(table)
        return 0

    if action == "show":
        sid = _resolve_session(args.name)
        vault = Vault.load(sid, create_if_missing=False)
        table = Table(title=f"Session Vault: {sid} (k = {vault.scale_factor:.6f})")
        table.add_column("Token", style="green")
        table.add_column("Original Value", style="yellow")
        for tok, orig in sorted(vault.reverse.items()):
            table.add_row(tok, orig)
        console.print(table)
        return 0

    if action == "purge":
        deleted = purge_session(args.name)
        if deleted:
            console.print(f"[green]Purged session vault:[/green] {args.name}")
            return 0
        console.print(f"[yellow]Session vault not found:[/yellow] {args.name}")
        return 1

    return 1


def _cmd_entities(args: argparse.Namespace) -> int:
    action = args.entities_action
    if action == "list":
        entities = load_entities()
        table = Table(title="Configured Entities (entities.yaml)")
        table.add_column("Category", style="cyan")
        table.add_column("Canonical Name", style="green")
        table.add_column("Aliases", style="yellow")
        for cat, entries in entities.items():
            for entry in entries:
                table.add_row(cat, entry["canonical"], ", ".join(entry.get("aliases", [])))
        console.print(table)
        return 0

    if action == "add":
        entry = add_entity(args.category, args.canonical, args.alias)
        console.print(
            f"[green]Saved entity:[/green] [{args.category.upper()}] {entry['canonical']} "
            f"(aliases: {', '.join(entry['aliases']) or 'none'})"
        )
        return 0

    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="veil",
        description="100% offline local data masking and unmasking CLI with proportional price scaling.",
    )
    parser.add_argument("--version", action="version", version=f"veil {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_clip = sub.add_parser("clip", help="Mask text currently in your clipboard.")
    p_clip.add_argument("--session", help="Session vault ID (defaults to active session).")
    p_clip.add_argument("--preview", action="store_true", help="Preview without modifying clipboard or vault.")
    p_clip.add_argument("--no-scale", action="store_true", help="Disable proportional currency scaling.")
    p_clip.set_defaults(func=_cmd_clip)

    p_unclip = sub.add_parser("unclip", help="Unmask LLM reply in your clipboard.")
    p_unclip.add_argument("--session", help="Session vault ID (defaults to active session).")
    p_unclip.add_argument("--preview", action="store_true", help="Preview without modifying clipboard.")
    p_unclip.add_argument("--no-unscale", action="store_true", help="Restore tokens without unscaling currency.")
    p_unclip.set_defaults(func=_cmd_unclip)

    p_mask = sub.add_parser("mask", help="Mask a .txt, .md, .csv, .xlsx, .docx, or .pdf file.")
    p_mask.add_argument("path", help="Input file path.")
    p_mask.add_argument("-o", "--output", help="Custom output file path.")
    p_mask.add_argument("--session", help="Session vault ID.")
    p_mask.add_argument("--preview", action="store_true", help="Dry-run preview without writing output.")
    p_mask.add_argument("--no-scale", action="store_true", help="Disable proportional price scaling.")
    p_mask.add_argument("--scale-cols", help="Comma-separated extra price column names for Excel/CSV.")
    p_mask.add_argument("--header-row", type=int, default=None, help="1-indexed header row for Excel/CSV (default: auto-detect).")
    p_mask.add_argument("--pdf-redact", action="store_true", help="Visually redact PDF in-place (requires pymupdf).")
    p_mask.set_defaults(func=_cmd_mask)

    p_unmask = sub.add_parser("unmask", help="Restore tokens and unscale prices in a file.")
    p_unmask.add_argument("path", help="Input masked file path.")
    p_unmask.add_argument("-o", "--output", help="Custom output file path.")
    p_unmask.add_argument("--session", help="Session vault ID.")
    p_unmask.add_argument("--preview", action="store_true", help="Dry-run preview without writing output.")
    p_unmask.add_argument("--no-unscale", action="store_true", help="Restore tokens without unscaling prices.")
    p_unmask.add_argument("--scale-cols", help="Comma-separated extra price column names for Excel/CSV.")
    p_unmask.add_argument("--header-row", type=int, default=None, help="1-indexed header row for Excel/CSV (default: auto-detect).")
    p_unmask.set_defaults(func=_cmd_unmask)

    p_sess = sub.add_parser("session", help="Manage local session vaults.")
    sess_sub = p_sess.add_subparsers(dest="session_action", required=True)
    s_new = sess_sub.add_parser("new", help="Create and activate a new session vault.")
    s_new.add_argument("name", help="Session ID.")
    s_use = sess_sub.add_parser("use", help="Switch active session vault.")
    s_use.add_argument("name", help="Existing session ID.")
    sess_sub.add_parser("list", help="List all local session vaults.")
    s_show = sess_sub.add_parser("show", help="Inspect mappings in a session vault.")
    s_show.add_argument("name", nargs="?", help="Session ID (defaults to active session).")
    s_purge = sess_sub.add_parser("purge", help="Delete a local session vault.")
    s_purge.add_argument("name", help="Session ID to delete.")
    p_sess.set_defaults(func=_cmd_session)

    p_ent = sub.add_parser("entities", help="Manage persistent custom entities in entities.yaml.")
    ent_sub = p_ent.add_subparsers(dest="entities_action", required=True)
    ent_sub.add_parser("list", help="List configured entities.")
    e_add = ent_sub.add_parser("add", help="Add an entity and optional aliases.")
    e_add.add_argument("category", help="Category (COMPANY, CLIENT, SUPPLIER, PRODUCT, PERSON).")
    e_add.add_argument("canonical", help="Canonical display name.")
    e_add.add_argument("--alias", action="append", default=[], help="Optional alias (repeatable).")
    p_ent.set_defaults(func=_cmd_entities)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        console.print(f"[red]Error:[/red] {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())

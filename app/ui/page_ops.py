"""Cross-thread UI helpers: the only place that talks to page.update directly."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import flet as ft

from .theme import PALETTE, Palette


def safe_update(page: ft.Page) -> bool:
    """Update page unless the Flet session has already been destroyed.

    Must only be called from the Flet event loop.
    """
    try:
        page.update()
        return True
    except RuntimeError as exc:
        if "destroyed session" in str(exc).lower():
            return False
        raise


def post_ui(page: ft.Page, fn: Callable[[], None]) -> None:
    """Run a UI mutation on the Flet loop from any thread."""
    try:
        page.loop.call_soon_threadsafe(fn)
    except Exception:
        fn()


def show_snackbar(page: ft.Page, text: str, color: str | None = None) -> None:
    def _show() -> None:
        try:
            page.show_dialog(ft.SnackBar(content=text, bgcolor=color))
        except RuntimeError as exc:
            if "destroyed session" in str(exc).lower():
                return
            raise

    try:
        page.loop.call_soon_threadsafe(_show)
    except Exception:
        _show()


def ensure_clipboard_service(page: ft.Page) -> tuple[ft.Clipboard, bool]:
    for service in page.services:
        if isinstance(service, ft.Clipboard):
            return service, False

    clipboard = ft.Clipboard()
    page.services.append(clipboard)
    return clipboard, True


def copy_to_clipboard(page: ft.Page, text: str, preview: str | None = None) -> bool:
    """Copy text via Flet Clipboard service (compatible with Flet 1.x)."""
    set_clipboard = getattr(page, "set_clipboard", None)
    if callable(set_clipboard):
        try:
            set_clipboard(text)
            show_copy_animation(page, preview or text)
            return True
        except Exception:
            pass

    try:
        clipboard_service, service_created = ensure_clipboard_service(page)
        if service_created:
            safe_update(page)
    except Exception:
        return False

    async def _copy_async() -> None:
        try:
            if service_created:
                await asyncio.sleep(0.05)
            await clipboard_service.set(text)
            show_copy_animation(page, preview or text)
        except Exception:
            show_snackbar(page, "Не удалось скопировать", color="#FF7A7A")

    try:
        page.run_task(_copy_async)
        return True
    except Exception:
        return False


def show_copy_animation(page: ft.Page, text: str, palette: Palette = PALETTE) -> None:
    """Small text-only confirmation of a copy action."""
    preview = text if len(text) <= 40 else text[:37] + "..."
    toast = ft.Container(
        content=ft.Text(f"Скопировано: {preview}", color=palette.text, size=11, weight=ft.FontWeight.W_600),
        padding=ft.Padding.symmetric(horizontal=16, vertical=8),
        bgcolor=palette.surface,
        border=ft.Border.all(1, palette.border),
        border_radius=8,
        animate_opacity=180,
        opacity=0,
        margin=ft.Margin.symmetric(horizontal=16, vertical=8),
    )
    page.overlay.append(toast)
    safe_update(page)
    toast.opacity = 1
    safe_update(page)

    async def fade_out() -> None:
        await asyncio.sleep(1.4)
        toast.opacity = 0
        safe_update(page)
        await asyncio.sleep(0.2)
        try:
            page.overlay.remove(toast)
        except (ValueError, RuntimeError):
            pass
        safe_update(page)

    page.run_task(fade_out)


async def scroll_list_to_end(list_view: ft.ListView) -> None:
    try:
        await asyncio.sleep(0)
        await list_view.scroll_to(offset=-1, duration=0)
    except RuntimeError as exc:
        if "destroyed session" in str(exc).lower():
            return
        raise
    except Exception:
        return


def set_autoscroll(page: ft.Page, list_view: ft.ListView, value: bool) -> None:
    safe_update(page)
    if value:
        page.run_task(scroll_list_to_end, list_view)


def copy_console(page: ft.Page, console_texts: list[str]) -> None:
    text = "\n".join(console_texts).strip()
    if not text:
        show_snackbar(page, "Нет логов для копирования")
        return
    if not copy_to_clipboard(page, text, "Логи скопированы"):
        show_snackbar(page, "Не удалось скопировать", color="#FF7A7A")

"""Palette and stateless control factories shared by all UI tabs."""

from __future__ import annotations

from dataclasses import dataclass

import flet as ft


@dataclass(frozen=True)
class Palette:
    bg: str
    surface: str
    surface_alt: str
    border: str
    text: str
    muted: str
    accent: str


# Dark theme with vivid readable text. 8px grid, 3 type sizes (15/13/11).
PALETTE = Palette(
    bg="#101318",
    surface="#181C24",
    surface_alt="#141820",
    border="#2E3745",
    text="#F5F7FA",
    muted="#B7C7DA",
    accent="#5BA8FF",
)


def apply_page_shell(page: ft.Page, palette: Palette = PALETTE) -> None:
    """Apply the window size, page alignment and Material theme."""
    page.title = "Chat Relay"
    page.window.width = 1200
    page.window.height = 700
    # The tab layouts are desktop grids; keep the window from collapsing
    # below the width/height where cards and form rows still fit.
    page.window.min_width = 980
    page.window.min_height = 640
    page.horizontal_alignment = ft.CrossAxisAlignment.STRETCH
    page.vertical_alignment = ft.MainAxisAlignment.START
    page.padding = 0
    page.theme = ft.Theme(
        color_scheme=ft.ColorScheme(
            primary=palette.accent,
            on_primary=palette.bg,
            surface=palette.surface,
            on_surface=palette.text,
            outline=palette.border,
        ),
        font_family="sans-serif",
        visual_density=ft.VisualDensity.COMPACT,
        use_material3=True,
    )
    page.bgcolor = palette.bg


def section_label(value: str, palette: Palette = PALETTE) -> ft.Text:
    return ft.Text(value.upper(), size=11, weight=ft.FontWeight.W_600, color=palette.muted)


def section_block(
    title: str,
    controls: list[ft.Control],
    *,
    expand: bool = False,
    spacing: int = 8,
    hint: str | None = None,
    aside: ft.Control | None = None,
    alignment: ft.MainAxisAlignment = ft.MainAxisAlignment.START,
    palette: Palette = PALETTE,
) -> ft.Column:
    """Card with an uppercase label. `expand` makes the card fill its slot.

    A hint is pinned to the bottom of an expanded card (unless content is
    centered) so the card reads as a panel instead of a stretched form.
    """
    body = list(controls)
    if hint:
        if expand and alignment == ft.MainAxisAlignment.START:
            body.append(ft.Container(expand=1))
        body.append(ft.Text(hint, size=11, color=palette.muted))
    inner = ft.Column(
        controls=body,
        spacing=spacing,
        tight=not expand,
        expand=expand,
        alignment=alignment,
        # Fields must span the card instead of keeping their intrinsic
        # 300px width when the window grows.
        horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
    )
    box = ft.Container(
        bgcolor=palette.surface,
        border=ft.Border.all(1, palette.border),
        border_radius=8,
        padding=16,
        content=inner,
        expand=expand,
    )
    title_row = ft.Row(
        controls=[section_label(title, palette), ft.Container(expand=1)] + ([aside] if aside else []),
        spacing=8,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    return ft.Column(
        controls=[title_row, box],
        spacing=8,
        tight=not expand,
        expand=expand,
    )


def empty_state(title: str, subtitle: str, palette: Palette = PALETTE) -> ft.Container:
    return ft.Container(
        padding=ft.Padding.symmetric(horizontal=16, vertical=40),
        content=ft.Column(
            controls=[
                ft.Text(title, size=13, color=palette.text),
                ft.Text(subtitle, size=11, color=palette.muted),
            ],
            spacing=4,
            tight=True,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )


def divider(palette: Palette = PALETTE) -> ft.Container:
    return ft.Container(height=1, bgcolor=palette.border)


def action_button(label: str, on_click, primary: bool = False, palette: Palette = PALETTE) -> ft.Control:
    if primary:
        return ft.FilledButton(
            content=label,
            on_click=on_click,
            style=ft.ButtonStyle(
                bgcolor=palette.accent,
                color=palette.bg,
                shape=ft.RoundedRectangleBorder(radius=8),
                padding=ft.Padding.symmetric(horizontal=16, vertical=10),
            ),
        )
    return ft.OutlinedButton(
        content=label,
        on_click=on_click,
        style=ft.ButtonStyle(
            color=palette.text,
            side=ft.BorderSide(1, palette.border),
            shape=ft.RoundedRectangleBorder(radius=8),
            padding=ft.Padding.symmetric(horizontal=16, vertical=10),
        ),
    )


def subtle_button(label: str, on_click, palette: Palette = PALETTE) -> ft.Control:
    return ft.TextButton(
        content=label,
        on_click=on_click,
        style=ft.ButtonStyle(
            color=palette.muted,
            padding=ft.Padding.symmetric(horizontal=8, vertical=8),
            shape=ft.RoundedRectangleBorder(radius=8),
        ),
    )


def switch_row(label: str, value: bool, on_change, palette: Palette = PALETTE) -> ft.Row:
    return ft.Row(
        controls=[
            ft.Text(label, size=13, color=palette.text, expand=True),
            ft.Switch(value=value, on_change=on_change, active_color=palette.accent),
        ],
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )


def role_row(control: ft.Control, palette: Palette = PALETTE) -> ft.Container:
    return ft.Container(
        alignment=ft.Alignment.CENTER_LEFT,
        padding=ft.Padding.symmetric(horizontal=4),
        border=ft.Border.only(bottom=ft.BorderSide(1, palette.border)),
        content=control,
    )


_DEFAULT_COLOR = object()


def text_field(
    label: str,
    *,
    password: bool = False,
    reveal: bool = False,
    value: str = "",
    expand: bool | int | None = False,
    text_size: int = 13,
    color: str | None | object = _DEFAULT_COLOR,
    palette: Palette = PALETTE,
) -> ft.TextField:
    """Create a dark-theme text field.

    ``expand=None`` / ``color=None`` omit the property entirely, which is how
    the pre-refactor filter fields were built.
    """
    resolved_color = palette.text if color is _DEFAULT_COLOR else color
    extra: dict[str, object] = {}
    if expand is not None:
        extra["expand"] = expand
    if resolved_color is not None:
        extra["color"] = resolved_color
    return ft.TextField(
        label=label,
        dense=True,
        password=password,
        can_reveal_password=reveal,
        value=value,
        text_size=text_size,
        label_style=ft.TextStyle(size=11, color=palette.muted),
        border_color=palette.border,
        focused_border_color=palette.accent,
        **extra,
    )

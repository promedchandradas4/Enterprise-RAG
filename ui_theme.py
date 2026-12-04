"""Shared look for the Gradio apps: one theme, one header, one set of component styles.

Usage in app.py:
    from ui_theme import THEME, CSS, header
    with gr.Blocks(title="...") as ui:
        gr.HTML(header("Title", "One-line description", ["tag", "tag"]))
    ui.launch(theme=THEME, css=CSS, inbrowser=True)

Change ACCENT to give each project its own colour.
"""

import html

import gradio as gr

ACCENT = "#1f4e79"

THEME = gr.themes.Base(
    primary_hue=gr.themes.colors.blue,
    neutral_hue=gr.themes.colors.slate,
    # System font stacks: no request to a font CDN (blocked on many corporate networks).
    # Inter / JetBrains Mono are still used where they are installed.
    font=["Inter", "system-ui", "-apple-system", "Segoe UI", "Roboto", "sans-serif"],
    font_mono=["JetBrains Mono", "ui-monospace", "Cascadia Code", "Consolas", "monospace"],
    radius_size=gr.themes.sizes.radius_md,
).set(
    body_background_fill="#f4f6f8",
    block_background_fill="white",
    block_border_width="1px",
    block_border_color="#dde3ea",
    block_shadow="none",
    block_label_background_fill="transparent",
    button_primary_background_fill=ACCENT,
    button_primary_background_fill_hover="#173d60",
    button_primary_text_color="white",
    button_secondary_background_fill="white",
    button_secondary_border_color="#c5ced8",
    input_border_color="#c5ced8",
    input_background_fill="white",
)

CSS = f"""
.gradio-container {{ max-width: 1280px !important; margin: 0 auto; }}
.app-header {{ background: {ACCENT}; color: #fff; border-radius: 10px; padding: 22px 28px; margin-bottom: 14px; box-sizing: border-box; }}
.app-header h1 {{ margin: 0 0 4px; font-size: 1.6rem; font-weight: 700; letter-spacing: -0.01em; color: #fff; }}
.app-header p {{ margin: 0; color: #dbe7f3; font-size: 0.98rem; max-width: 80ch; }}
.app-header .tags {{ margin-top: 12px; display: flex; gap: 6px; flex-wrap: wrap; }}
.app-header .tag {{ color: #fff; font-size: 0.78rem; background: rgba(255,255,255,.16); border-radius: 999px; padding: 2px 10px; }}
.badge {{ display: inline-block; font-size: 11px; font-weight: 700; color: #fff; padding: 1px 7px; border-radius: 4px; }}
footer {{ display: none !important; }}

/* access badges - every pair is >= 4.5:1 (WCAG AA) for 11-12px text */
.badge-public {{ background: #2e7d32; }}
.badge-internal {{ background: #1565c0; }}
.badge-confidential {{ background: #b45309; }}
.badge-restricted {{ background: #c62828; }}
.cited {{ font-size: 11px; font-weight: 700; color: #1f4e79; background: #e6eef6; border-radius: 4px; padding: 1px 6px; }}

/* sources panel */
.sources-panel {{ position: sticky; top: 12px; align-self: flex-start; max-height: calc(100vh - 24px); overflow-y: auto; box-sizing: border-box; }}
.sources-title {{ font-size: 1rem; font-weight: 700; margin: 0 0 8px; }}
.sources-query {{ font-size: 0.85rem; color: #475569; margin: 0 0 10px; }}
.sources-empty, .sources-loading {{ color: #475569; font-size: 0.9rem; padding: 12px; border: 1px dashed #c5ced8; border-radius: 8px; }}
.source {{ border: 1px solid #dde3ea; border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; background: #fff; }}
.source summary {{ cursor: pointer; line-height: 1.5; overflow-wrap: anywhere; }}
.source pre {{ white-space: pre-wrap; font-size: 0.82rem; max-height: 260px; overflow-y: auto; margin: 8px 0 0; }}

/* identity + composer */
.whoami {{ margin: 0 0 6px; font-size: 0.88rem; color: #334155; }}
.logout-link {{ color: #991b1b; font-weight: 700; text-decoration: underline; }}
.whoami.warn {{ color: #7c2d12; background: #fff7ed; border-left: 4px solid #b45309; padding: 6px 10px; border-radius: 6px; }}
.composer {{ align-items: stretch; gap: 8px; flex-shrink: 0; }}
.composer .block {{ border: 0 !important; padding: 0 !important; box-shadow: none !important; background: transparent !important; }}
.new-chat {{ max-width: 220px; align-self: flex-start; }}
:focus-visible {{ outline: 3px solid #1f4e79 !important; outline-offset: 2px; }}
html, body {{ overflow: auto !important; }}
.gradio-container {{ min-height: 100vh !important; overflow-y: auto !important; overflow-x: hidden !important; padding: 12px 16px !important; }}
.gradio-container > div {{ max-width: 1280px; }}
#chat {{ box-sizing: border-box; overflow-y: auto !important; }}
.sources-panel > div {{ max-height: inherit; overflow-y: auto; }}
@media (min-width: 981px) {{
  .app-header {{ height: 64px; padding: 12px 18px; margin-bottom: 8px; display: flex; flex-direction: column; justify-content: center; }}
  .app-header h1 {{ margin: 0; font-size: 1.25rem; }}
  .app-header p {{ display: none; }}
  .app-header .tags {{ display: none; }}
  #chat {{ height: clamp(280px, calc(100dvh - 300px), 620px) !important; min-height: 280px; }}
  .whoami {{ margin: 0 0 3px; }}
  .whoami.warn {{ padding: 4px 8px; }}
  .composer {{ margin-top: 4px !important; }}
  .new-chat {{ margin-top: 2px !important; }}
  .sources-panel {{ max-height: calc(100dvh - 84px); }}
  .sources-empty, .sources-loading {{ min-height: 120px; }}
}}

@media (max-width: 768px) {{
  .app-header {{ min-height: 48px; height: 48px; }}
  .sources-panel {{ position: static; }}
  .whoami.warn {{ font-size: 0.78rem; padding: 4px 6px; }}
}}
@media (max-width: 980px) {{
  .app-header {{ padding: 10px 14px; margin-bottom: 6px; }}
  .app-header p {{ display: none; }}
  .app-header .tags {{ display: none; }}
  .app-header h1 {{ font-size: 1.15rem; }}
  #chat {{ height: 220px !important; min-height: 180px; }}
  .gradio-container {{ padding: 8px !important; }}
  .whoami {{ margin-bottom: 4px; }}
  .sources-panel {{ max-height: 320px; }}
}}
@media (max-width: 520px) {{
  .app-header {{ padding: 8px 10px; }}
  .app-header h1 {{ font-size: 1rem; }}
  .sources-panel {{ max-height: 180px; }}
  .composer {{ margin-top: 4px !important; }}
  .new-chat {{ margin-top: 2px !important; }}
}}
@media (prefers-reduced-motion: reduce) {{ * {{ transition: none !important; animation: none !important; }} }}
"""


def header(title: str, subtitle: str, tags: list[str] | None = None) -> str:
    chips = "".join(f'<span class="tag">{html.escape(t)}</span>' for t in tags or [])
    return (f'<div class="app-header"><h1>{html.escape(title)}</h1><p>{html.escape(subtitle)}</p>'
            f'<div class="tags">{chips}</div></div>')

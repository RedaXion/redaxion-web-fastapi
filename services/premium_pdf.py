"""
premium_pdf.py — Generador editorial de PDFs académicos de RedaXion (estilo revista/apunte de élite).

Replica exactamente la estética de los apuntes premium de RedaXion:
  - Encabezado superior con "REDAXION ACADÉMICO — <Materia>", logo RedaXion y línea divisoria.
  - Banner de portada con bordes redondeados y subtítulo de paleta.
  - Encabezados de sección con barra lateral de acento y fondo pastel redondeado.
  - Recuadros de "■ Concepto Clave" y "■ Perla Clínica" con barra lateral y fondo suave.
  - Tablas comparativas Markdown estilizadas con encabezado de color y filas alternadas.
  - Esquemas conceptuales Kroki (Mermaid) enmarcados con pie de figura.
  - Pie de página con "Página X de Y".

Paletas soportadas:
  - "azul elegante"   (#1F4E79 / #2F5597 / #D9E1F2)
  - "verde elegante"  (Verde Perry el Ornitorrinco: #05595B / #0E8388 / #D2EBE7)
  - "rojo elegante"   (#8B1E24 / #B22222 / #F8D7DA)
"""

import os
import re
import json
import html
import time
import requests
from PIL import Image as PILImage

from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.colors import HexColor, white
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    Image as RLImage
)
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_JUSTIFY
from reportlab.pdfgen import canvas

from services.kroki_integration import generate_kroki_visual

# ─────────────────────────────────────────────────────────────────────────────
# PALETAS DE COLOR EDITORIALES
# ─────────────────────────────────────────────────────────────────────────────

PALETAS_EDITORIALES = {
    "azul elegante": {
        "nombre":       "Paleta Azul Elegante",
        "primario":     "#1F4E79",
        "secundario":   "#2F5597",
        "acento":       "#41719C",
        "pastel":       "#D9E1F2",
        "suave":        "#F2F5F9",
        "borde":        "#8EA9DB",
        "fila_par":     "#F7FAFC",
        "callout_text": "#16365C",
        "muted":        "#5A6B82",
    },
    # Verde Elegante = Verde Perry el Ornitorrinco (Teal Acuoso)
    "verde elegante": {
        "nombre":       "Paleta Verde Elegante",
        "primario":     "#05595B",
        "secundario":   "#0E8388",
        "acento":       "#2EAF9E",
        "pastel":       "#D2EBE7",
        "suave":        "#F0FAF8",
        "borde":        "#79B4B7",
        "fila_par":     "#F4FBFA",
        "callout_text": "#0A383A",
        "muted":        "#526E6D",
    },
    "rojo elegante": {
        "nombre":       "Paleta Rojo Elegante",
        "primario":     "#8B1E24",
        "secundario":   "#B22222",
        "acento":       "#C84B31",
        "pastel":       "#F8D7DA",
        "suave":        "#FDF4F5",
        "borde":        "#E29A9F",
        "fila_par":     "#FEF8F8",
        "callout_text": "#5C1116",
        "muted":        "#7A5659",
    },
}

# Alias
PALETAS_EDITORIALES["verde perry"] = PALETAS_EDITORIALES["verde elegante"]
PALETAS_EDITORIALES["perry"] = PALETAS_EDITORIALES["verde elegante"]

GRIS_TEXTO = HexColor("#1F2937")
BLANCO = white


def get_palette(color_name: str) -> dict:
    key = (color_name or "azul elegante").strip().lower()
    return PALETAS_EDITORIALES.get(key, PALETAS_EDITORIALES["azul elegante"])


def md_to_rl(text: str, bold_color: str = None) -> str:
    """Convierte negritas (**...**) y cursivas (*...*) de Markdown a XML seguro para ReportLab."""
    escaped = html.escape(text, quote=False)
    # Limpiar posibles etiquetas <formula>...</formula>
    escaped = re.sub(r"&lt;formula&gt;(.*?)&lt;/formula&gt;", r"<i>\1</i>", escaped)
    if bold_color:
        escaped = re.sub(r"\*\*([^*]+)\*\*", rf'<b><font color="{bold_color}">\1</font></b>', escaped)
    else:
        escaped = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<i>\1</i>", escaped)
    return escaped


def _safe_p(markup: str, style) -> Paragraph:
    """Crea un Paragraph seguro: si ReportLab rechaza alguna etiqueta rara, cae a texto plano escapado."""
    try:
        return Paragraph(markup, style)
    except Exception:
        plain = html.escape(re.sub(r"<[^>]+>", "", markup), quote=False)
        return Paragraph(plain, style)


# ─────────────────────────────────────────────────────────────────────────────
# DETECCIÓN AUTOMÁTICA DE MATERIA Y TÍTULO (APIs GRATUITAS)
# ─────────────────────────────────────────────────────────────────────────────

def identificar_materia_y_titulo(raw_text: str, base_name: str) -> dict:
    """
    Detecta la materia, título académico principal y subtítulo de encabezado
    usando las APIs gratuitas (Gemini Free -> Groq Free).
    """
    words = raw_text.split()
    mid = len(words) // 2
    sample = (
        " ".join(words[:700])
        + "\n\n[...]\n\n"
        + " ".join(words[mid:mid + 400])
        + "\n\n[...]\n\n"
        + " ".join(words[-400:])
    )

    system_prompt = "Eres un editor académico experto que responde estrictamente en JSON válido sin texto adicional."
    user_prompt = f"""Analiza la siguiente transcripción de una clase universitaria (nombre de archivo: "{base_name}") y determina:
1. Un título académico formal, claro y atractivo para la portada del documento.
2. El nombre de la asignatura o disciplina (ej. "Medicina Interna", "Histología y Anatomía Veterinaria", "Farmacología").
3. Un subtítulo corto (máx. 60 caracteres) con el eje temático para el encabezado superior.

Transcripción:
{sample}

Responde SOLO en JSON:
{{
  "titulo_documento": "Título Completo y Claro de la Clase",
  "materia": "Nombre de la Asignatura",
  "subtitulo_encabezado": "Eje Temático Principal"
}}"""

    raw_out = None

    # 1. Gemini Free
    gemini_key = os.getenv("GEMINI_API_KEY")
    if gemini_key:
        for gmodel in ("gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"):
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{gmodel}:generateContent?key={gemini_key}",
                    json={
                        "systemInstruction": {"parts": [{"text": system_prompt}]},
                        "contents": [{"parts": [{"text": user_prompt}]}],
                        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 350},
                    },
                    timeout=30,
                )
                if r.status_code == 200:
                    parts = r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
                    raw_out = "".join(p.get("text", "") for p in parts).strip()
                    break
                if r.status_code in (401, 403) or "leaked" in r.text.lower():
                    break
            except Exception:
                pass

    # 2. Groq Free
    groq_key = os.getenv("GROQ_API_KEY")
    if not raw_out and groq_key:
        for gmodel in ("openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"):
            try:
                r = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                    json={
                        "model": gmodel,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "temperature": 0.1,
                        "max_tokens": 400,
                    },
                    timeout=30,
                )
                if r.status_code == 200:
                    txt = r.json()["choices"][0]["message"]["content"].strip()
                    raw_out = re.sub(r"<think>.*?</think>\s*", "", txt, flags=re.DOTALL).strip()
                    break
            except Exception:
                pass

    if raw_out:
        try:
            match = re.search(r"\{.*\}", raw_out, re.DOTALL)
            if match:
                info = json.loads(match.group(0))
                if info.get("titulo_documento"):
                    info["titulo_documento"] = info["titulo_documento"].lstrip("#").strip()
                    print(f"✅ [Título] {info.get('materia')} — {info.get('titulo_documento')}")
                    return info
        except Exception as e:
            print(f"⚠️ No se pudo parsear JSON de título ({e}), usando nombre de archivo.")

    return {
        "titulo_documento": base_name,
        "materia": "Apunte Universitario",
        "subtitulo_encabezado": base_name,
    }


# ─────────────────────────────────────────────────────────────────────────────
# GENERACIÓN DE ESQUEMAS CONCEPTUALES KROKI (REUTILIZADOS EN PDF + DOCX)
# ─────────────────────────────────────────────────────────────────────────────

def generar_diagramas_kroki(academic_text: str, color_theme: str, work_dir: str, max_visuals: int = 7) -> dict:
    """
    Selecciona las secciones más densas del documento y genera esquemas Mermaid vía Kroki
    usando la paleta elegida. Retorna dict: section_title -> (img_path, section_title).
    """
    print(f"\n🎨 Generando esquemas conceptuales Kroki (tema: {color_theme})...")
    lines = academic_text.split("\n")
    sections = []
    current_sec = {"title": "Generalidades", "content": []}

    for line in lines:
        s = line.strip()
        if s.startswith("### ") or s.startswith("## "):
            if current_sec["content"]:
                sections.append(current_sec)
            t = re.sub(r"^#{2,3}\s+", "", s).strip()
            current_sec = {"title": t, "content": []}
        elif s and not s.startswith("|") and not s.startswith(">"):
            current_sec["content"].append(s)
    if current_sec["content"]:
        sections.append(current_sec)

    sections_sorted = sorted(sections, key=lambda x: len(" ".join(x["content"]).split()), reverse=True)
    selected = sections_sorted[:min(max_visuals, len(sections_sorted))]

    diagram_map = {}
    for idx, sec in enumerate(selected, 1):
        sec_title = sec["title"]
        ctx = " ".join(sec["content"][:4])
        prompt = f"{sec_title}. {ctx}"
        print(f"   [{idx}/{len(selected)}] Diagrama para: '{sec_title}'")
        try:
            stream = generate_kroki_visual(prompt, color_theme=color_theme)
            if stream:
                img_path = os.path.join(work_dir, f"kroki_visual_{idx}.png")
                with open(img_path, "wb") as f:
                    f.write(stream.getvalue())
                diagram_map[sec_title] = (img_path, sec_title)
                print(f"   ✅ Guardado ({os.path.getsize(img_path)//1024} KB)")
        except Exception as e:
            print(f"   ⚠️ Error generando diagrama {idx}: {e}")
        if idx < len(selected):
            time.sleep(0.6)

    print(f"✅ Esquemas generados: {len(diagram_map)}/{len(selected)}")
    return diagram_map


# ─────────────────────────────────────────────────────────────────────────────
# CANVAS NUMERADO CON ENCABEZADO, LOGO Y PIE DE PÁGINA
# ─────────────────────────────────────────────────────────────────────────────

class RedaXionEditorialCanvas(canvas.Canvas):
    def __init__(self, *args, subhead="", palette=None, logo_path=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []
        self.subhead = subhead
        self.palette = palette or PALETAS_EDITORIALES["azul elegante"]
        self.logo_path = logo_path

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_page_decorations(num_pages)
            super().showPage()
        super().save()

    def draw_page_decorations(self, total_pages):
        width, height = letter
        margin = 36
        pal = self.palette
        c_prim = HexColor(pal["primario"])
        c_sec  = HexColor(pal["secundario"])
        c_suave = HexColor(pal["suave"])
        c_borde = HexColor(pal["borde"])
        c_muted = HexColor(pal["muted"])

        self.saveState()

        # Logo RedaXion arriba a la derecha
        if self.logo_path and os.path.exists(self.logo_path):
            try:
                self.drawImage(
                    self.logo_path, width - margin - 46, height - 34,
                    width=46, height=23, preserveAspectRatio=True, mask="auto"
                )
            except Exception:
                pass

        # Encabezado izquierdo
        self.setFont("Helvetica-Bold", 8)
        self.setFillColor(c_prim)
        self.drawString(margin, height - 25, "REDAXION ACADÉMICO")

        self.setFont("Helvetica-Oblique", 7.5)
        self.setFillColor(c_muted)
        sub_text = f"— {self.subhead}" if self.subhead else ""
        self.drawString(margin + 105, height - 25, sub_text[:85])

        # Línea separadora superior
        self.setStrokeColor(c_borde)
        self.setLineWidth(0.75)
        self.line(margin, height - 36, width - margin, height - 36)

        # Banda inferior del footer
        self.setFillColor(c_suave)
        self.rect(0, 0, width, 24, fill=1, stroke=0)

        self.setStrokeColor(c_borde)
        self.setLineWidth(0.5)
        self.line(margin, 24, width - margin, 24)

        self.setFont("Helvetica", 7.5)
        self.setFillColor(c_prim)
        self.drawString(
            margin, 8,
            f"RedaXion  |  Transcripción & Redacción Académica Estructurada  •  {pal['nombre']}"
        )

        self.setFont("Helvetica-Bold", 8)
        self.setFillColor(c_sec)
        self.drawRightString(width - margin, 8, f"Página {self._pageNumber} de {total_pages}")

        self.restoreState()


# ─────────────────────────────────────────────────────────────────────────────
# COMPILADOR PRINCIPAL DE PDF EDITORIAL PREMIUM
# ─────────────────────────────────────────────────────────────────────────────

def compile_premium_pdf(
    academic_text: str,
    pdf_path: str,
    color_theme: str = "azul elegante",
    info: dict = None,
    diagram_map: dict = None,
    fallback_title: str = "Transcripción Académica",
) -> str:
    """
    Compila el texto estructurado en Markdown en un PDF editorial de nivel revista.
    """
    pal = get_palette(color_theme)
    c_prim    = HexColor(pal["primario"])
    c_sec     = HexColor(pal["secundario"])
    c_pastel  = HexColor(pal["pastel"])
    c_suave   = HexColor(pal["suave"])
    c_borde   = HexColor(pal["borde"])
    c_filapar = HexColor(pal["fila_par"])
    c_callout = HexColor(pal["callout_text"])

    info = info or {}
    print(f"📄 Compilando PDF Editorial Premium ({pal['nombre']}): {os.path.basename(pdf_path)}")

    doc = SimpleDocTemplate(
        pdf_path,
        pagesize=letter,
        leftMargin=36, rightMargin=36, topMargin=46, bottomMargin=34,
    )

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="RXCoverTitle", fontName="Helvetica-Bold", fontSize=16.5, textColor=BLANCO, alignment=TA_CENTER, leading=21, spaceAfter=4))
    styles.add(ParagraphStyle(name="RXCoverSubtitle", fontName="Helvetica", fontSize=9.5, textColor=c_pastel, alignment=TA_CENTER, leading=13))
    styles.add(ParagraphStyle(name="RXSecHeading", fontName="Helvetica-Bold", fontSize=11.5, textColor=c_prim, alignment=TA_LEFT, leading=14.5))
    styles.add(ParagraphStyle(name="RXBody", fontName="Helvetica", fontSize=9.2, textColor=GRIS_TEXTO, alignment=TA_JUSTIFY, leading=14, spaceBefore=3, spaceAfter=4))
    styles.add(ParagraphStyle(name="RXBullet", fontName="Helvetica", fontSize=9.2, textColor=GRIS_TEXTO, alignment=TA_LEFT, leading=13.5, leftIndent=14, firstLineIndent=-10, spaceBefore=2, spaceAfter=2))
    styles.add(ParagraphStyle(name="RXCallout", fontName="Helvetica", fontSize=8.8, textColor=c_callout, alignment=TA_JUSTIFY, leading=13))
    styles.add(ParagraphStyle(name="RXCaption", fontName="Helvetica-Bold", fontSize=8, textColor=c_prim, alignment=TA_CENTER, leading=11, spaceBefore=3, spaceAfter=3))
    styles.add(ParagraphStyle(name="RXTableHeader", fontName="Helvetica-Bold", fontSize=8.5, textColor=BLANCO, alignment=TA_CENTER, leading=11))
    styles.add(ParagraphStyle(name="RXTableCell", fontName="Helvetica", fontSize=8.2, textColor=GRIS_TEXTO, alignment=TA_LEFT, leading=11))

    story = []
    page_width, _ = letter
    content_width = page_width - 72

    lines = academic_text.split("\n")
    main_title = (info.get("titulo_documento") or fallback_title).lstrip("#").strip()

    # Hero cover banner
    banner_data = [
        [Paragraph(md_to_rl(main_title), styles["RXCoverTitle"])],
        [Paragraph(f"Transcripción Académica Estructurada  •  Motor RedaXion AI  •  {pal['nombre']}", styles["RXCoverSubtitle"])],
    ]
    banner_table = Table(banner_data, colWidths=[content_width])
    banner_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), c_prim),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 16),
        ("RIGHTPADDING", (0, 0), (-1, -1), 16),
        ("TOPPADDING", (0, 0), (-1, -1), 14),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
        ("ROUNDEDCORNERS", [6, 6, 6, 6]),
    ]))
    story.append(banner_table)
    story.append(Spacer(1, 12))

    inserted_diagrams = set()
    i = 0
    while i < len(lines):
        clean = lines[i].strip()
        if not clean or clean == "---":
            i += 1
            continue

        # Ignorar si se repite exactamente el título principal como ##
        if clean.startswith("## ") and clean[3:].strip().lower() == main_title.lower():
            i += 1
            continue

        # Tablas Markdown
        if clean.startswith("|") and clean.endswith("|"):
            table_lines = []
            while i < len(lines) and lines[i].strip().startswith("|") and lines[i].strip().endswith("|"):
                table_lines.append(lines[i].strip())
                i += 1
            parsed_rows = []
            for t_line in table_lines:
                cells = [c.strip() for c in t_line.split("|")[1:-1]]
                if all(re.match(r"^:?-+:?$", c) for c in cells if c):
                    continue
                if cells:
                    parsed_rows.append(cells)
            if len(parsed_rows) >= 2:
                num_cols = max(len(r) for r in parsed_rows)
                if num_cols > 0:
                    col_w = content_width / num_cols
                    formatted_table_data = []
                    for row_idx, row in enumerate(parsed_rows):
                        padded = row + [""] * (num_cols - len(row))
                        row_data = []
                        for col in padded:
                            col_html = md_to_rl(col)
                            if row_idx == 0:
                                row_data.append(_safe_p(f"<b>{col_html}</b>", styles["RXTableHeader"]))
                            else:
                                row_data.append(_safe_p(col_html, styles["RXTableCell"]))
                        formatted_table_data.append(row_data)
                    rl_table = Table(formatted_table_data, colWidths=[col_w] * num_cols, repeatRows=1)
                    t_style = [
                        ("BACKGROUND", (0, 0), (-1, 0), c_prim),
                        ("ALIGN", (0, 0), (-1, 0), "CENTER"),
                        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                        ("BOX", (0, 0), (-1, -1), 0.75, c_borde),
                        ("INNERGRID", (0, 0), (-1, -1), 0.5, c_borde),
                        ("TOPPADDING", (0, 0), (-1, -1), 5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                        ("LEFTPADDING", (0, 0), (-1, -1), 6),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ]
                    for r_idx in range(1, len(formatted_table_data)):
                        bg = c_filapar if r_idx % 2 == 1 else HexColor("#FFFFFF")
                        t_style.append(("BACKGROUND", (0, r_idx), (-1, r_idx), bg))
                    rl_table.setStyle(TableStyle(t_style))
                    story.append(Spacer(1, 4))
                    story.append(rl_table)
                    story.append(Spacer(1, 6))
            continue

        # Subtítulo / Sección (##, ###, ####)
        if clean.startswith("## ") or clean.startswith("### ") or clean.startswith("#### "):
            sec_title = re.sub(r"^#{2,4}\s+", "", clean).strip()
            sec_cell = Paragraph(md_to_rl(sec_title), styles["RXSecHeading"])
            sec_table = Table([[sec_cell]], colWidths=[content_width])
            sec_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), c_pastel),
                ("LINEBEFORE", (0, 0), (0, -1), 3.5, c_sec),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("ROUNDEDCORNERS", [0, 5, 5, 0]),
            ]))
            story.append(Spacer(1, 8))
            story.append(sec_table)
            story.append(Spacer(1, 4))

            if diagram_map and sec_title in diagram_map and sec_title not in inserted_diagrams:
                inserted_diagrams.add(sec_title)
                img_path, d_title = diagram_map[sec_title]
                if os.path.exists(img_path):
                    try:
                        with PILImage.open(img_path) as im:
                            w, h = im.size
                        aspect = h / max(1, w)
                        img_w = min(content_width * 0.95, 410)
                        img_h = min(210, img_w * aspect)
                        rl_img = RLImage(img_path, width=img_w, height=img_h)
                        box = Table(
                            [
                                [rl_img],
                                [Paragraph(f"<b>Figura:</b> Esquema Conceptual — {md_to_rl(d_title)}", styles["RXCaption"])],
                            ],
                            colWidths=[content_width],
                        )
                        box.setStyle(TableStyle([
                            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                            ("BACKGROUND", (0, 0), (-1, -1), c_suave),
                            ("BOX", (0, 0), (-1, -1), 0.5, c_borde),
                            ("TOPPADDING", (0, 0), (-1, -1), 6),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                            ("ROUNDEDCORNERS", [5, 5, 5, 5]),
                        ]))
                        story.append(Spacer(1, 3))
                        story.append(box)
                        story.append(Spacer(1, 6))
                    except Exception as e:
                        print(f"⚠️ Error insertando imagen en PDF: {e}")
            i += 1
            continue

        # Callouts (> **Concepto Clave:** ... / > **Perla Clínica:** ...)
        if clean.startswith(">"):
            callout_lines = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                callout_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            callout_raw = " ".join(l for l in callout_lines if l)
            if callout_raw:
                callout_html = md_to_rl(callout_raw, bold_color=pal["primario"])
                c_p = _safe_p(f'<font color="{pal["primario"]}">■</font> {callout_html}', styles["RXCallout"])
                c_table = Table([[c_p]], colWidths=[content_width])
                c_table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, -1), c_suave),
                    ("LINEBEFORE", (0, 0), (0, -1), 3, c_sec),
                    ("LEFTPADDING", (0, 0), (-1, -1), 10),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("ROUNDEDCORNERS", [0, 4, 4, 0]),
                ]))
                story.append(Spacer(1, 3))
                story.append(c_table)
                story.append(Spacer(1, 4))
            continue

        # Viñetas y texto normal
        is_bullet = clean.startswith("- ") or clean.startswith("* ") or bool(re.match(r"^\d+\.\s", clean))
        formatted = re.sub(r"^[-*]\s+|\d+\.\s+", "", clean) if is_bullet else clean
        formatted_html = md_to_rl(formatted, bold_color=pal["primario"])

        if is_bullet:
            story.append(_safe_p(f'<font color="{pal["secundario"]}">&bull;</font> {formatted_html}', styles["RXBullet"]))
        else:
            story.append(_safe_p(formatted_html, styles["RXBody"]))
        i += 1

    materia = info.get("materia") or "Apunte Académico"
    subtitulo = info.get("subtitulo_encabezado") or main_title
    subhead = f"{materia} — {subtitulo}"

    logo_path = os.path.join(os.getcwd(), "static", "img", "logo_redaxion.png")
    if not os.path.exists(logo_path):
        logo_path = os.path.join(os.getcwd(), "static", "img", "logo.png")

    def canvas_factory(*args, **kwargs):
        return RedaXionEditorialCanvas(*args, subhead=subhead, palette=pal, logo_path=logo_path, **kwargs)

    doc.build(story, canvasmaker=canvas_factory)
    print(f"✅ PDF Editorial Premium listo: {pdf_path} ({os.path.getsize(pdf_path)/1024:.1f} KB)")
    return pdf_path

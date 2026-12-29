"""Rebuild Dubai_Urban_Agent_Command_Pitch.pptx (13 slides, 16:9, dark slate theme).

Every text box is measured with the real Segoe UI font metrics and auto-shrunk to fit; the build raises if any
text cannot fit its box, so the deck has zero text overflow by construction.  `python build_pitch_deck.py preview`
also writes PNG wireframe previews of every slide to _deck_preview/ (delete the folder when done).
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml import parse_xml
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "Dubai_Urban_Agent_Command_Pitch.pptx"
VIDEO = ROOT / "Dubai_Urban_Agent_Command_Full_Pitch.mp4"
PREVIEW = ROOT / "_deck_preview"

BG, TXT, MUTED = "0B1120", "F8FAFC", "94A3B8"
PANEL, PANEL2, LINE = "111A2E", "16233F", "26354F"
EM, AM, RD, SKY = "10B981", "F59E0B", "EF4444", "38BDF8"
FONT = "Segoe UI"
FD = Path(r"C:\Windows\Fonts")
SW, SH = 13.333, 7.5


def rgb(h):
    return RGBColor.from_string(h)


def mix(a, b, t):
    ca = [int(a[i:i + 2], 16) for i in (0, 2, 4)]
    cb = [int(b[i:i + 2], 16) for i in (0, 2, 4)]
    return "".join(f"{int(ca[i] * (1 - t) + cb[i] * t):02X}" for i in range(3))


# ------------------------------------------------------------------------------------------------
# text measuring (Segoe UI metrics -> inches)
# ------------------------------------------------------------------------------------------------
_F: dict = {}


def _font(bold: bool):
    k = bold
    if k not in _F:
        _F[k] = ImageFont.truetype(str(FD / ("segoeuib.ttf" if bold else "segoeui.ttf")), 200)
    return _F[k]


def width_in(text: str, size: float, bold: bool) -> float:
    return _font(bold).getlength(text) / 200 * size / 72 * 1.03  # 3% safety


LINE_H = 1.36  # Segoe UI line height / font size (ascent+descent+gap) with safety


class P:
    """paragraph spec"""

    def __init__(self, runs, bullet=False, after=4, size=None, color=None, bold=None, align=None, bcolor=None):
        self.runs = [(runs, {})] if isinstance(runs, str) else [(r, {}) if isinstance(r, str) else r for r in runs]
        self.bullet, self.after, self.size, self.color, self.bold, self.align, self.bcolor = bullet, after, size, color, bold, align, bcolor


BUL_IND = 0.22


def layout_par(p: P, size: float, bold_default: bool, w: float):
    """greedy word wrap -> list of lines; each line = list of (word_with_space, bold, color)"""
    avail = w - (BUL_IND if p.bullet else 0)
    toks = []
    for text, st in p.runs:
        b = st.get("bold", p.bold if p.bold is not None else bold_default)
        c = st.get("color", p.color)
        for i, wd in enumerate(text.split(" ")):
            if wd == "":
                continue
            toks.append((wd, b, c))
    lines, cur, cw = [], [], 0.0
    sp = width_in(" ", size, False)
    for wd, b, c in toks:
        ww = width_in(wd, size, b)
        add = ww + (sp if cur else 0)
        if cur and cw + add > avail:
            lines.append(cur)
            cur, cw = [(wd, b, c)], ww
        else:
            cur.append((wd, b, c))
            cw += add
        if ww > avail + 0.01:
            raise RuntimeError(f"single word too wide: {wd!r} ({ww:.2f}in > {avail:.2f}in)")
    if cur:
        lines.append(cur)
    return lines


# ------------------------------------------------------------------------------------------------
# Deck wrapper: draws into pptx and a display list (for the wireframe preview)
# ------------------------------------------------------------------------------------------------
class Slide:
    def __init__(self, deck, idx):
        self.deck = deck
        self.idx = idx
        self.s = deck.prs.slides.add_slide(deck.prs.slide_layouts[6])
        self.s.background.fill.solid()
        self.s.background.fill.fore_color.rgb = rgb(BG)
        self.dl: list = []

    # -- shapes
    def rect(self, x, y, w, h, fill=PANEL, line=None, lw=1.0, r=0.12, shape=None):
        shp = self.s.shapes.add_shape(shape or (MSO_SHAPE.ROUNDED_RECTANGLE if r else MSO_SHAPE.RECTANGLE), Inches(x), Inches(y), Inches(w), Inches(h))
        if r and shape is None:
            shp.adjustments[0] = min(0.5, r / min(w, h))
        if fill:
            shp.fill.solid()
            shp.fill.fore_color.rgb = rgb(fill)
        else:
            shp.fill.background()
        if line:
            shp.line.color.rgb = rgb(line)
            shp.line.width = Pt(lw)
        else:
            shp.line.fill.background()
        shp.shadow.inherit = False
        self.dl.append(("rect", x, y, w, h, fill, line, r, shape == MSO_SHAPE.OVAL))
        return shp

    def oval(self, x, y, d, fill, line=None, lw=1.5):
        return self.rect(x, y, d, d, fill, line, lw, r=0, shape=MSO_SHAPE.OVAL)

    def text(self, x, y, w, h, paras, size=14, color=TXT, bold=False, align="l", anchor="t", min_size=None, ml=0.06, mt=0.03, shape=None):
        """paras: str | P | list of those. Auto-shrinks to fit (w,h); raises if impossible."""
        if isinstance(paras, (str, P)):
            paras = [paras]
        paras = [P(p) if isinstance(p, str) else p for p in paras]
        inner_w = w - 2 * ml
        inner_h = h - 2 * mt
        s = size
        floor = min_size or size * 0.72
        while True:
            tot, laid = 0.0, []
            for p in paras:
                ps = (p.size if p.size else s) * (s / size) if p.size else s
                lines = layout_par(p, ps, bold, inner_w)
                laid.append((p, ps, lines))
                tot += len(lines) * ps * LINE_H / 72 + p.after / 72
            tot -= paras[-1].after / 72
            if tot <= inner_h + 1e-6:
                break
            s -= 0.5
            if s < floor:
                txt = " ".join(r[0] for r in paras[0].runs)[:60]
                raise RuntimeError(f"slide {self.idx}: text overflow ({tot:.2f}in > {inner_h:.2f}in) in {w}x{h}: {txt!r}")
        tb = shape if shape is not None else self.s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = tb.text_frame
        tf.word_wrap = True
        tf.auto_size = None
        tf.margin_left = tf.margin_right = Inches(ml)
        tf.margin_top = tf.margin_bottom = Inches(mt)
        tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}[anchor]
        for i, (p, ps, lines) in enumerate(laid):
            para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            para.alignment = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}[p.align or align]
            para.space_after = Pt(p.after)
            para.line_spacing = 1.0
            for text, st in p.runs:
                r = para.add_run()
                r.text = text
                f = r.font
                f.name = FONT
                f.size = Pt(ps)
                f.bold = st.get("bold", p.bold if p.bold is not None else bold)
                f.color.rgb = rgb(st.get("color", p.color or color))
            if p.bullet:
                pPr = para._p.get_or_add_pPr()
                pPr.set("marL", str(int(Inches(BUL_IND))))
                pPr.set("indent", str(-int(Inches(BUL_IND))))
                bc = parse_xml(f'<a:buClr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:srgbClr val="{p.bcolor or EM}"/></a:buClr>')
                bf = parse_xml('<a:buFont xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" typeface="Arial"/>')
                bu = parse_xml('<a:buChar xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" char="&#8226;"/>')
                for el in (bc, bf, bu):
                    pPr.append(el)
        self.dl.append(("text", x, y, w, h, laid, color, bold, align, anchor, ml, mt))
        return tb

    def card(self, x, y, w, h, accent=None, fill=PANEL, bar=True, r=0.14):
        self.rect(x, y, w, h, fill, mix(LINE, accent, 0.35) if accent else LINE, 1.0, r=r)
        if accent and bar:
            self.rect(x + 0.18, y, w - 0.36, 0.06, accent, None, r=0, shape=MSO_SHAPE.RECTANGLE)
            # round-trip the top bar visually: cover with rounded corners isn't possible natively; keep slim bar inset
        return

    def badge(self, x, y, w, h, label, color, size=11, fill=None):
        shp = self.rect(x, y, w, h, fill or mix(BG, color, 0.18), color, 1.25, r=h / 2)
        self.text(x, y, w, h, P(label, align="c", after=0), size=size, color=color, bold=True, anchor="m", ml=0.04, mt=0.0, shape=shp)
        return shp

    def arrow(self, x1, y1, x2, y2, color=EM, lw=2.25):
        c = self.s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
        c.line.color.rgb = rgb(color)
        c.line.width = Pt(lw)
        ln = c.line._get_or_add_ln()
        ln.append(ln.makeelement(qn("a:tailEnd"), {"type": "triangle", "w": "med", "len": "med"}))
        self.dl.append(("arrow", x1, y1, x2, y2, color, lw))

    def picture(self, data: bytes, x, y, w, line=EM):
        img = Image.open(io.BytesIO(data))
        h = w * img.height / img.width
        pic = self.s.shapes.add_picture(io.BytesIO(data), Inches(x), Inches(y), width=Inches(w))
        pic.line.color.rgb = rgb(line)
        pic.line.width = Pt(1.5)
        self.dl.append(("pic", x, y, w, h, img.copy()))
        return h

    # -- header / footer
    def header(self, eyebrow, title, right_chips=None):
        self.text(0.6, 0.32, 8.0, 0.32, P(eyebrow, after=0), size=12, color=EM, bold=True)
        self.text(0.6, 0.62, 12.1, 0.72, P(title, after=0), size=30, bold=True, anchor="m", min_size=22)
        self.footer()

    def footer(self):
        self.text(0.6, 7.08, 7.0, 0.3, P("Dubai Urban Agent Command  \u00b7  Ed25519-signed A2A receipts  \u00b7  Mandatory UAE Pass governance", after=0),
                  size=10, color=MUTED)
        self.text(11.7, 7.08, 1.05, 0.3, P(f"{self.idx} / 13", align="r", after=0), size=10, color=MUTED, bold=True)

    # -- table
    def table(self, x, y, colw, header, rows, size=12, hsize=11, col_styles=None, min_row=0.5, pad=0.09):
        """rows: list of list[str | P]; col_styles: per-col dict(color,bold,align,fill). returns total height"""
        nrow, ncol = len(rows) + 1, len(colw)

        def need(cell, w, sz, bold):
            paras = [cell] if isinstance(cell, (str, P)) else cell
            paras = [P(c) if isinstance(c, str) else c for c in paras]
            t = 0
            for p in paras:
                t += len(layout_par(p, sz, bold, w - 2 * pad)) * sz * LINE_H / 72 + p.after / 72
            return t - paras[-1].after / 72 + 0.12

        heights = [max(0.42, max(need(header[c], colw[c], hsize, True) for c in range(ncol)))]
        for r in rows:
            hh = 0
            for c in range(ncol):
                st = (col_styles or [{}] * ncol)[c]
                hh = max(hh, need(r[c], colw[c], size, st.get("bold", False)))
            heights.append(max(min_row, hh))
        total = sum(heights)
        gf = self.s.shapes.add_table(nrow, ncol, Inches(x), Inches(y), Inches(sum(colw)), Inches(total))
        tbl = gf.table
        tblPr = tbl._tbl.tblPr
        for a in ("firstRow", "bandRow"):
            tblPr.set(a, "0")
        sid = tblPr.find(qn("a:tableStyleId"))
        if sid is None:
            sid = tblPr.makeelement(qn("a:tableStyleId"), {})
            tblPr.append(sid)
        sid.text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"  # No Style, No Grid
        for c in range(ncol):
            tbl.columns[c].width = Inches(colw[c])
        for r in range(nrow):
            tbl.rows[r].height = Inches(heights[r])
        dl_cells = []
        for r in range(nrow):
            for c in range(ncol):
                cell = tbl.cell(r, c)
                st = (col_styles or [{}] * ncol)[c] if r > 0 else {}
                content = header[c] if r == 0 else rows[r - 1][c]
                fill = mix(PANEL2, EM, 0.10) if r == 0 else (PANEL if r % 2 else mix(PANEL, BG, 0.45))
                if st.get("fill") and r > 0:
                    fill = st["fill"][r - 1] if isinstance(st["fill"], list) else st["fill"]
                cell.fill.solid()
                cell.fill.fore_color.rgb = rgb(fill)
                cell.margin_left = cell.margin_right = Inches(pad)
                cell.margin_top = cell.margin_bottom = Inches(0.05)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                tf = cell.text_frame
                tf.word_wrap = True
                paras = [content] if isinstance(content, (str, P)) else content
                paras = [P(p) if isinstance(p, str) else p for p in paras]
                for i, p in enumerate(paras):
                    para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                    para.alignment = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER}[p.align or st.get("align", "l")]
                    para.space_after = Pt(p.after)
                    for text, rs in p.runs:
                        rn = para.add_run()
                        rn.text = text
                        rn.font.name = FONT
                        rn.font.size = Pt(hsize if r == 0 else size)
                        rn.font.bold = True if r == 0 else rs.get("bold", p.bold if p.bold is not None else st.get("bold", False))
                        col = EM if r == 0 else rs.get("color", p.color or (st["color"][r - 1] if isinstance(st.get("color"), list) else st.get("color", TXT)))
                        rn.font.color.rgb = rgb(col)
                tcPr = cell._tc.get_or_add_tcPr()
                bl = parse_xml(
                    '<a:lnB xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" w="12700"><a:solidFill><a:srgbClr val="%s"/></a:solidFill></a:lnB>' % LINE)
                tcPr.insert(0, bl)
                for tag in ("lnT", "lnR", "lnL"):
                    nl = parse_xml('<a:%s xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" w="0"><a:noFill/></a:%s>' % (tag, tag))
                    tcPr.insert(0, nl)
                # (order lnL, lnR, lnT, lnB, fill) is restored below
                kids = {k.tag: k for k in tcPr}
                for k in list(tcPr):
                    tcPr.remove(k)
                for tag in ("a:lnL", "a:lnR", "a:lnT", "a:lnB"):
                    if qn(tag) in kids:
                        tcPr.append(kids[qn(tag)])
                for k, v in kids.items():
                    if k not in [qn(t) for t in ("a:lnL", "a:lnR", "a:lnT", "a:lnB")]:
                        tcPr.append(v)
                lay = [(p, (hsize if r == 0 else size), layout_par(p, (hsize if r == 0 else size), True if r == 0 else st.get("bold", False), colw[c] - 2 * pad)) for p in paras]
                dl_cells.append((r, c, fill, lay, EM if r == 0 else (st["color"][r - 1] if isinstance(st.get("color"), list) else st.get("color", TXT)), r == 0 or st.get("bold", False), st.get("align", "l")))
        self.dl.append(("table", x, y, colw, heights, dl_cells, pad))
        return total


class Deck:
    def __init__(self):
        self.prs = Presentation()
        self.prs.slide_width = Inches(SW)
        self.prs.slide_height = Inches(SH)
        self.slides: list[Slide] = []

    def new(self):
        s = Slide(self, len(self.slides) + 1)
        self.slides.append(s)
        return s


# ------------------------------------------------------------------------------------------------
# screenshots (real captures from the recorded live dashboard)
# ------------------------------------------------------------------------------------------------
def grab_frames():
    if not VIDEO.exists():
        return None
    from moviepy import VideoFileClip

    out = []
    with VideoFileClip(str(VIDEO)) as c:
        # shot_2: crisis map (red, 94%, 4 signed receipts) with the UAE Pass modal (bidirectional sliders) on top.
        crisis = Image.fromarray(c.get_frame(68.0)).convert("RGB")
        modal = Image.fromarray(c.get_frame(82.0)).convert("RGB")
        crisis.paste(modal.crop((612, 0, 1308, 1080)), (612, 0))
        # shot_3: recovered grid, all zones green, 6/6 Ed25519 verified
        resolved = Image.fromarray(c.get_frame(113.5)).convert("RGB")
        for im in (crisis, resolved):
            buf = io.BytesIO()
            im.resize((1600, 900), Image.LANCZOS).save(buf, "PNG", optimize=True)
            out.append(buf.getvalue())
    return out


# ------------------------------------------------------------------------------------------------
# slides
# ------------------------------------------------------------------------------------------------
def pipeline_chips(sl: Slide, active: int):
    """tiny 4-agent progress tracker (top-right) for agent slides"""
    names = ["Telemetry", "Forecasting", "Negotiation", "Guardrail + Actuation"]
    widths = [1.05, 1.15, 1.2, 1.95]
    x = 12.73 - (sum(widths) + 0.1 * 3)
    for i, (n, w) in enumerate(zip(names, widths)):
        col = EM if i == active else MUTED
        sl.badge(x, 0.36, w, 0.3, n, col, size=9, fill=mix(BG, EM, 0.25) if i == active else BG)
        x += w + 0.1


def s1(d: Deck):
    sl = d.new()
    sl.text(0.6, 0.55, 9.0, 0.34, P("DUBAI D33  \u00b7  2040 URBAN MASTER PLAN  \u00b7  MULTI-AGENT CONTROL LOOP", after=0), size=13, color=EM, bold=True)
    sl.text(0.6, 0.95, 12.1, 1.1, P("Dubai Urban Agent Command", after=0), size=54, bold=True, anchor="m")
    sl.text(0.6, 2.1, 12.1, 0.55, P("Verifiable Cross-Agency Urban Orchestration for Dubai's D33 & 2040 Vision", after=0), size=22, color=MUTED, anchor="m")
    pill = [("DEWA", "Power Grid", "Substation load and district-cooling demand", AM),
            ("SALIK", "Road Corridors", "Dynamic tolling on Sheikh Zayed Road", SKY),
            ("RTA", "Metro Network", "Headways and driverless ATS frequency", EM)]
    cw, gap = 3.6, 0.65
    for i, (tag, ttl, desc, col) in enumerate(pill):
        x = 0.6 + i * (cw + gap)
        sl.card(x, 3.0, cw, 2.2, col)
        sl.badge(x + 0.3, 3.3, 1.2, 0.4, tag, col, size=13)
        sl.text(x + 0.3, 3.85, cw - 0.6, 0.55, P(ttl, after=0), size=24, bold=True, anchor="m")
        sl.text(x + 0.3, 4.45, cw - 0.6, 0.6, P(desc, after=0), size=14, color=MUTED)
        if i < 2:
            sl.oval(x + cw + (gap - 0.46) / 2, 3.0 + 1.1 - 0.23, 0.46, mix(BG, EM, 0.2), EM, 1.5)
            sl.text(x + cw + (gap - 0.46) / 2, 3.0 + 1.1 - 0.23, 0.46, 0.46, P("+", align="c", after=0), size=20, color=EM, bold=True, anchor="m", ml=0, mt=0)
    sl.rect(0.6, 5.55, 12.13, 1.2, mix(PANEL, EM, 0.07), mix(LINE, EM, 0.4), 1.0, r=0.16)
    sl.text(0.9, 5.55, 1.6, 1.2, P("UNIFIED BY", after=0), size=14, color=MUTED, bold=True, anchor="m")
    sl.badge(2.55, 5.8, 4.7, 0.7, "Ed25519 Cryptographic Receipts", EM, size=17)
    sl.badge(7.5, 5.8, 4.9, 0.7, "Mandatory UAE Pass Governance", AM, size=17)
    sl.footer()


def s2(d: Deck):
    sl = d.new()
    sl.header("THE PROBLEM  \u00b7  STRATEGIC ALIGNMENT", "The Problem & Strategic Alignment: Dubai D33 and 2040")
    # left
    lx, ly, lw_, lh = 0.6, 1.55, 5.6, 5.3
    sl.card(lx, ly, lw_, lh, RD)
    sl.text(lx + 0.3, ly + 0.22, lw_ - 0.6, 0.45, P("The Urban Bottleneck", after=0), size=22, color=RD, bold=True, anchor="m")
    for i, (num, lab, col) in enumerate([("94%", "DEWA substation load", RD), ("89%", "Salik congestion", RD), ("45\u201360 min", "manual phone chains", AM)]):
        bx = lx + 0.3 + i * 1.7
        sl.rect(bx, ly + 0.85, 1.55, 1.1, mix(BG, col, 0.12), mix(LINE, col, 0.5), 1.0, r=0.12)
        sl.text(bx, ly + 0.9, 1.55, 0.55, P(num, align="c", after=0), size=24 if len(num) < 5 else 19, color=col, bold=True, anchor="m", ml=0.02)
        sl.text(bx, ly + 1.45, 1.55, 0.45, P(lab, align="c", after=0), size=10.5, color=MUTED, anchor="t", ml=0.04)
    sl.text(lx + 0.3, ly + 2.2, lw_ - 0.6, 2.95, [
        P([("Compound surges", {"bold": True}), " (e.g. a Dubai Marina Waterfront Event + 46\u00b0C Summer Heatwave) spike DEWA substation load to 94% and Salik congestion to 89%."], bullet=True, bcolor=RD, after=9),
        P([("Siloed manual phone chains", {"bold": True}), " take 45\u201360 minutes, risking brownouts and gridlock."], bullet=True, bcolor=RD, after=9),
        P([("Static day-before toll hikes", {"bold": True}), " hurt local businesses."], bullet=True, bcolor=RD, after=0),
    ], size=15)
    # right
    rx, rw = 6.45, 6.28
    sl.text(rx, 1.5, rw, 0.4, P("Dubai Government Alignment", after=0), size=18, color=EM, bold=True, anchor="m")
    cards = [
        ("Dubai Economic Agenda (D33)", EM, "Protects urban productivity and retail continuity: relief for residents without fully giving up the business side, while accelerating Digital Dubai's AI Integration Matrix."),
        ("Dubai 2040 Urban Master Plan", AM, "Advances sustainable, transit-oriented 20-minute cities: shorter commutes and cleaner air for residents through dynamic Metro boosts and smarter load-shifting."),
        ("Net-Zero 2050 & City AI Agent Vision", SKY, "Bridges cross-entity physical actuation across DEWA, RTA and Salik with sovereign human accountability."),
    ]
    cy, ch_ = 2.0, 1.55
    for i, (t, col, body) in enumerate(cards):
        y = cy + i * (ch_ + 0.12)
        sl.card(rx, y, rw, ch_, col)
        sl.text(rx + 0.25, y + 0.14, rw - 0.5, 0.4, P(t, after=0), size=16, color=col, bold=True, anchor="m")
        sl.text(rx + 0.25, y + 0.58, rw - 0.5, 0.92, P(body, after=0), size=13.5)
    sl.footer()


def s3(d: Deck, frames):
    sl = d.new()
    sl.header("END-TO-END AGENTIC FLOW", "End-to-End Agentic Flow & Live Demo Proof")
    nodes = [("Live Telemetry", "2.5s pulse", SKY, ""), ("Telemetry Agent", "detect breaches", SKY, "1"), ("Forecasting Agent", "60-min cascade", SKY, "2"),
             ("Negotiation Agent", "LLM \u00b7 dual-ROI", AM, "3"), ("Guardrail Agent", "risk tier + caps", RD, "4"),
             ("UAE Pass Gate", "mandatory \u00b7 bidirectional sliders", EM, "H"), ("Actuation Agent", "red \u2192 green", EM, "5")]
    nw, gap, x0, y0, nh = 1.27, 0.54, 0.6, 1.5, 1.6
    for i, (t, sub, col, num) in enumerate(nodes):
        x = x0 + i * (nw + gap)
        sl.card(x, y0, nw, nh, col)
        if num:
            sl.oval(x + 0.1, y0 + 0.18, 0.34, mix(BG, col, 0.25), col, 1.25)
            sl.text(x + 0.1, y0 + 0.18, 0.34, 0.34, P(num, align="c", after=0), size=11, color=col, bold=True, anchor="m", ml=0, mt=0)
        else:
            sl.oval(x + 0.1, y0 + 0.18, 0.34, col, None)
        sl.text(x + 0.03, y0 + 0.58, nw - 0.06, 0.55, P(t, align="c", after=0), size=11.5, bold=True, anchor="m", ml=0.03)
        sl.text(x + 0.03, y0 + 1.12, nw - 0.06, 0.45, P(sub, align="c", after=0), size=9, color=MUTED, anchor="t", ml=0.03, min_size=8)
        if i < len(nodes) - 1:
            ax = x + nw + 0.03
            sl.arrow(ax, y0 + 0.8, ax + gap - 0.06, y0 + 0.8, EM, 2.25)
            sl.text(x + nw, y0 + 0.88, gap, 0.42, [P("SHA-256", align="c", after=0), P("+ Ed25519", align="c", after=0)], size=8, color=EM, bold=True, ml=0, mt=0, min_size=7)
    # bottom: screenshots or KPI cards
    by = 3.45
    kpis = [("Residents", "shorter, calmer commutes", EM), ("Cleaner grid", "less peak load and CO\u2082", EM), ("Business", "protected, not sacrificed", AM), ("6/6", "Ed25519 verified", EM)]
    if frames:
        iw = 4.85
        caps = ["UAE Pass gate: per-lever bidirectional sliders (live capture)", "Recovery: all zones green, 6/6 Ed25519 verified (live capture)"]
        for i, fr in enumerate(frames):
            x = 0.6 + i * (iw + 0.2)
            h = sl.picture(fr, x, by, iw)
            sl.text(x, by + h + 0.05, iw, 0.32, P(caps[i], after=0), size=10.5, color=MUTED)
        kx, kw = 0.6 + 2 * (iw + 0.2), 12.73 - (0.6 + 2 * (iw + 0.2))
        for j, (v, l, col) in enumerate(kpis):
            y = by + j * 0.92
            sl.rect(kx, y, kw, 0.82, mix(BG, col, 0.1), mix(LINE, col, 0.5), 1.0, r=0.12)
            sl.text(kx, y + 0.04, kw, 0.46, P(v, align="c", after=0), size=20, color=col, bold=True, anchor="m", ml=0.03)
            sl.text(kx, y + 0.5, kw, 0.28, P(l, align="c", after=0), size=10, color=MUTED, ml=0.03, mt=0.0)
    else:
        kw = (12.13 - 3 * 0.25) / 4
        for j, (v, l, col) in enumerate(kpis):
            x = 0.6 + j * (kw + 0.25)
            sl.card(x, by + 0.4, kw, 2.4, col)
            sl.text(x, by + 0.8, kw, 0.9, P(v, align="c", after=0), size=34, color=col, bold=True, anchor="m")
            sl.text(x, by + 1.8, kw, 0.5, P(l, align="c", after=0), size=15, color=MUTED)


def agent_slide(d: Deck, n, active, eyebrow, title, role, prod, effort, safety, chain):
    sl = d.new()
    sl.header(eyebrow, title)
    pipeline_chips(sl, active)
    cw, gap, x0, y0, h = 3.9, 0.215, 0.6, 1.55, 3.95
    cols = [("Role & Prototype Behavior", EM, role, None), ("Production Upgrade", AM, prod, effort), ("Safety & Security", RD, safety, None)]
    for i, (ttl, col, paras, eff) in enumerate(cols):
        x = x0 + i * (cw + gap)
        sl.card(x, y0, cw, h, col)
        sl.text(x + 0.25, y0 + 0.2, cw - 0.5, 0.45, P(ttl, after=0), size=17, color=col, bold=True, anchor="m")
        top = y0 + 0.75
        if eff:
            ecol = EM if eff == "EASY" else AM
            sl.badge(x + 0.28, top, 2.4, 0.38, f"COMPLEXITY: {eff}", ecol, size=11)
            top += 0.55
        sl.text(x + 0.25, top, cw - 0.5, y0 + h - top - 0.2, [P(p, bullet=True, bcolor=col, after=10) if not isinstance(p, P) else p for p in paras], size=15.5, min_size=12)
    signed_band(sl, chain)
    return sl


def signed_band(sl: Slide, chain):
    """bottom band: the signed receipt hand-off this agent produces (alternating actor / receipt chips)"""
    by, bh = 5.7, 1.2
    sl.rect(0.6, by, 12.13, bh, mix(PANEL, EM, 0.07), mix(LINE, EM, 0.4), 1.0, r=0.16)
    sl.text(0.85, by + 0.08, 8.0, 0.32, P("SIGNED HANDOFF  \u00b7  every arrow carries SHA-256 + Ed25519", after=0), size=11, color=MUTED, bold=True, anchor="m")
    sz, pad = 12.5, 0.3
    while True:
        ws = [width_in(t, sz, True) + 2 * pad for t in chain]
        gap = (11.63 - sum(ws)) / (len(chain) - 1)
        if gap >= 0.5 or sz <= 10.5:
            break
        sz -= 0.5
        pad = 0.22 if len(chain) > 3 else 0.3
    if gap < 0.42:
        raise RuntimeError(f"handoff band too wide (gap {gap:.2f})")
    x = 0.85
    for i, (t, w) in enumerate(zip(chain, ws)):
        receipt = t.isupper() and "_" in t
        sl.badge(x, by + 0.55, w, 0.46, t, AM if receipt else EM, size=sz)
        if i < len(chain) - 1:
            sl.arrow(x + w + 0.05, by + 0.78, x + w + gap - 0.05, by + 0.78, EM, 2.0)
        x += w + gap


def table_slide(d: Deck, eyebrow, title, hdr, rows, note, colw, size=12):
    sl = d.new()
    sl.header(eyebrow, title)
    eff_col = [EM if r[1] == "EASY" else AM for r in rows]
    styles = [{"bold": True}, {"align": "c", "bold": True, "color": eff_col, "fill": [mix(PANEL, c, 0.12) for c in eff_col]}, {"color": MUTED}, {}]
    total = sl.table(0.6, 1.55, colw, hdr, rows, size=size, hsize=12, col_styles=styles, min_row=0.9)
    y = 1.55 + total + 0.25
    sl.rect(0.6, y, 12.13, 0.7, mix(PANEL, EM, 0.08), mix(LINE, EM, 0.4), 1.0, r=0.14)
    sl.text(0.85, y, 11.6, 0.7, P(note, after=0), size=14, anchor="m")
    if y + 0.7 > 7.0:
        raise RuntimeError("table slide too tall")
    return sl


def qa_slide(d: Deck, eyebrow, title, rows, start):
    sl = d.new()
    sl.header(eyebrow, title)
    colw = [0.55, 4.0, 7.58]
    body = [[str(start + i), P(q, bold=True), a] for i, (q, a) in enumerate(rows)]
    tot = sl.table(0.6, 1.5, colw, ["#", "Judge question", "Our answer"], body, size=12.5, hsize=12.5, min_row=0.62,
                   col_styles=[{"align": "c", "bold": True, "color": EM}, {"bold": True}, {}])
    if 1.5 + tot > 7.0:
        raise RuntimeError(f"Q&A table too tall: {tot:.2f}")
    return sl


def s10(d: Deck):
    sl = d.new()
    sl.header("PHASE 2  \u00b7  URBAN LEVERS", "Expanding City Regulation: Phase 2 Urban Levers")
    sl.rect(0.6, 1.45, 12.13, 0.62, mix(PANEL, EM, 0.1), EM, 1.25, r=0.14)
    sl.text(0.85, 1.45, 11.6, 0.62, P("Modular Architecture: Adding New Levers Without Rewriting Core Agents", after=0), size=19, color=EM, bold=True, anchor="m")
    cards = [
        ("DEWA V2G & EV Supercharger Throttling", AM, "Temporarily throttles non-essential public fast-chargers and draws from stationary battery banks (\u22123% to \u22125% instant substation load)."),
        ("RTA Feeder Bus & Dubai Ferry / Water Taxi Surge", SKY, "Deploys electric feeder buses and Marina Water Taxis on high-frequency loops to clear last-mile waterfront crowds."),
        ("AI Adaptive Traffic Signal Green-Wave", EM, "Adjusts signal timings along Al Sufouh Rd and Marina exits to prioritize outbound flow and bus lanes, cutting idling tCO\u2082."),
        ("Commercial Mall Pre-Cooling & Facade Dimming", RD, "Dims non-critical architectural lighting by 30% and adjusts atrium setpoints by 1.5\u00b0C during peak windows."),
    ]
    cw, ch_, gx, gy = 5.95, 2.15, 0.23, 0.2
    for i, (t, col, body) in enumerate(cards):
        x = 0.6 + (i % 2) * (cw + gx)
        y = 2.3 + (i // 2) * (ch_ + gy)
        sl.card(x, y, cw, ch_, col)
        sl.oval(x + 0.28, y + 0.25, 0.5, mix(BG, col, 0.25), col, 1.5)
        sl.text(x + 0.28, y + 0.25, 0.5, 0.5, P(str(i + 1), align="c", after=0), size=17, color=col, bold=True, anchor="m", ml=0, mt=0)
        sl.text(x + 0.95, y + 0.2, cw - 1.2, 0.62, P(t, after=0), size=16.5, bold=True, anchor="m", min_size=13)
        sl.text(x + 0.3, y + 0.95, cw - 0.6, 1.1, P(body, after=0), size=14.5, color="CBD5E1")


def s13(d: Deck):
    sl = d.new()
    sl.text(0.6, 0.5, 12.1, 0.34, P("CLOSING SUMMARY  \u00b7  LIVE DEMO TAKEAWAY", after=0), size=13, color=EM, bold=True)
    sl.text(0.6, 0.95, 12.1, 1.75, [P("Dubai Urban Agent Command:", after=0), P([("Fast, Fair, and ", {}), ("Cryptographically Accountable", {"color": EM})], after=0)], size=40, bold=True, anchor="m")
    ms = [("< 3 Sec", "Cross-Agency Negotiation", EM), ("100%", "Mandatory UAE Pass Governance", AM), ("6/6", "Ed25519 Verified Audit Trail", EM)]
    cw, gap = 3.85, 0.29
    for i, (v, l, col) in enumerate(ms):
        x = 0.6 + i * (cw + gap)
        sl.card(x, 3.0, cw, 2.35, col)
        sl.text(x, 3.2, cw, 1.15, P(v, align="c", after=0), size=54, color=col, bold=True, anchor="m")
        sl.text(x + 0.2, 4.4, cw - 0.4, 0.75, P(l, align="c", after=0), size=18, color=TXT, anchor="t")
    sl.rect(0.6, 5.75, 12.13, 1.0, mix(PANEL, EM, 0.08), mix(LINE, EM, 0.45), 1.0, r=0.16)
    sl.text(0.9, 5.75, 11.5, 1.0, P("Ready for live interactive walkthrough (http://localhost:3000) & offline JSON-LD audit inspection.", after=0), size=18, anchor="m")
    sl.footer()


def build(preview=False):
    d = Deck()
    frames = grab_frames()
    s1(d)
    s2(d)
    s3(d, frames)
    agent_slide(
        d, 1, 0, "AGENT 1 OF 4", "Agent 1: Telemetry Agent \u2014 Real-Time Anomaly Detection",
        ["Continuously watches DEWA substation load, Salik corridor congestion and Metro headways.",
         "Detects threshold breaches (>85% DEWA or >80% Salik) in milliseconds and emits signed alerts."],
        ["Swap the seed CSV / simulator for live Kafka / REST streams from DEWA Smart Grid SCADA and RTA Salik gates.",
         "Add TimescaleDB historical baselines for anomaly context."], "EASY",
        ["100% deterministic Python: zero LLM hallucination risk.",
         "Cross-correlates 3 independent sensor domains to reject single-sensor spoofing.",
         "Signs every alert with its isolated Ed25519 private key."],
        ["Telemetry Agent", "TELEMETRY_ALERT", "Forecasting Agent"])
    agent_slide(
        d, 2, 1, "AGENT 2 OF 4", "Agent 2: Forecasting Agent \u2014 60-Minute Cascade Prediction",
        ["Computes minutes-to-substation thermal trip (100% ceiling) under 46\u00b0C heat stress.",
         "Models Sheikh Zayed Road spillover into Business Bay and Downtown over a 60-minute horizon."],
        ["Upgrade thermal-margin formulas to XGBoost / LightGBM load models.",
         "Add Spatio-Temporal GNNs trained on historical DEWA peak curves, RTA gate speeds and NCM weather feeds."], "MEDIUM",
        ["Deterministic physics / ML bounds: outputs clipped to [0\u2013100%].",
         "Immutable signed forecast_report prevents downstream agents from altering risk severity."],
        ["Forecasting Agent", "FORECAST_REPORT", "Negotiation Agent"])
    agent_slide(
        d, 3, 2, "AGENT 3 OF 4", "Agent 3: Negotiation Agent \u2014 Dual-ROI Multi-Objective Optimization",
        ["Uses LLM reasoning (gpt-4o-mini / Claude) to balance Business ROI (AED) against Societal ROI (CO\u2082 & commuter time).",
         "Pairs dynamic Salik pricing with Metro frequency boosts and district cooling shifts."],
        ["Point .env to a Sovereign UAE-hosted LLM (Jais / Falcon or UAE North private cloud).",
         "Zero city telemetry leaves national borders."], "EASY",
        ["Neuro-Symbolic Containment: constrained by strict Pydantic schemas and hard engineering caps.",
         "If the LLM times out or fails, it seamlessly falls back to a deterministic 12-policy simulator optimizer."],
        ["Negotiation Agent", "POLICY_PROPOSAL", "Guardrail Agent"])
    agent_slide(
        d, 4, 3, "AGENT 4 OF 4", "Agent 4: Guardrail & Actuation + Mandatory UAE Pass",
        ["Classifies risk tiers (ELEVATED_RISK vs. WITHIN_SAFE_BOUNDS).",
         "Halts at a LangGraph checkpoint for mandatory UAE Pass approval with bidirectional human sliders.",
         "Executes 5-tick recovery + automated TTL sunset de-escalation."],
        ["Connect Actuation outputs to Salik's Tariff Engine & VMS signs, RTA's driverless Metro ATS and Empower / Tabreed OpenADR cooling gateways.",
         "Integrate official UAE Pass OAuth2 / Signing API & HSM key storage."], "MEDIUM",
        ["Defense-in-Depth: hard Python interlocks refuse execution without a verified uae_pass_human Ed25519 signature.",
         "Edge agency PLCs validate signatures before moving physical switches."],
        ["Guardrail Agent", "HOTL_ESCALATION", "UAE Pass Operator", "HOTL_DECISION", "Actuation Agent"])
    table_slide(
        d, "PRODUCTION READINESS  \u00b7  BACKEND", "Production Readiness: Backend Upgrades (Easy \u2192 Medium)",
        ["Component", "Effort", "Prototype (today)", "Production target"],
        [["1. Data Ingestion", "EASY", "Seed CSV", "Live DEWA SCADA, RTA GTFS-Realtime & NCM Kafka / REST feeds"],
         ["2. State & Audit Ledger", "EASY", "In-memory LangGraph MemorySaver", "PostgreSQL checkpointer + append-only WORM compliance table for permanent JSON-LD audit replay"],
         ["3. Cryptographic Key Custody", "MEDIUM", "Server-memory Ed25519 keys", "Agency-isolated HSM / Cloud KMS + official UAE Pass Digital Signature API"],
         ["4. Post-Recovery Sunset & Alerts", "MEDIUM", "Manual Reset button", "Automated 30-min Green TTL step-down loop + webhooks to SZR VMS boards, Waze / RTA S'hail and DEWA Smart App"]],
        "Every upgrade is a swap-in behind the same agent contracts and signed-receipt schema: no rewrite of the core loop.",
        [2.75, 1.05, 3.0, 5.33], size=14)
    table_slide(
        d, "PRODUCTION READINESS  \u00b7  FRONTEND", "Production Readiness: Frontend Command Center Upgrades (Easy \u2192 Medium)",
        ["Component", "Effort", "Prototype (today)", "Production target"],
        [["1. Geospatial Engine", "MEDIUM", "Custom 3-zone SVG radar map", "Deck.gl / Esri ArcGIS Enterprise with live Makani GIS polygons, 3D buildings and real-time Metro train positions"],
         ["2. City-Wide Scale & Clustering", "MEDIUM", "Single Peak DEWA Load KPI", "Hierarchical rollup across 130+ substations (City Avg % + Hotspot Peak % + auto-zooming sector clusters)"],
         ["3. Multi-Incident Triage", "EASY", "Single active incident view", "Parallel Incident Queue Drawer managing simultaneous surges across Marina, Deira, DWTC and Expo City via isolated thread_ids"],
         ["4. Role-Based Access & Compliance", "EASY", "Open demo bar", "UAE Pass SSO / RBAC restricting slider overrides to duty directors, with compliance audit exports open to regulators"]],
        "The command center scales from 3 zones to the whole city without changing the approval or audit model.",
        [2.75, 1.05, 2.85, 5.48], size=14)
    s10(d)
    qa_slide(d, "JUDGE Q&A  \u00b7  PART 1", "Anticipated Judge Q&A (1/2): Strategy & Architecture", [
        ("Why not schedule adjustments manually the day before?", "Static schedules are siloed and penalize businesses all afternoon; our agents intervene at the exact breach minute for the shortest window."),
        ("Why 4 agents instead of 1 LLM prompt?", "Separation of duties: only Negotiation uses an LLM, while Telemetry, Forecasting and Guardrails run deterministic Python immune to hallucinations."),
        ("How does this differ from Dubai's existing DEWA / RTA AI agents?", "Dubai excels at single-agency services; we provide the missing cross-entity physical coordination layer with cryptographic provenance."),
        ("How does the Forecasting Agent predict 60 minutes ahead?", "Deterministic thermal trip margins and congestion spillover curves today, designed to plug directly into XGBoost and Spatio-Temporal GNNs in production."),
        ("What if the LLM API fails or hallucinates?", "Pydantic bounds clamp outputs, and API timeouts trigger an automatic fallback to our deterministic 12-policy multi-objective optimizer."),
        ("How do you scale from 3 zones to all 130+ Dubai substations?", "Lightweight stateless watchers poll continuously at near-zero cost, spinning up parallel LangGraph threads only when a district breaches thresholds."),
        ("Are the simulator numbers official DEWA / RTA figures?", "Realistic synthetic baselines modeled on Dubai Pulse schemas so the digital twin runs offline, ready to swap into live SCADA / GTFS feeds."),
    ], 1)
    qa_slide(d, "JUDGE Q&A  \u00b7  PART 2", "Anticipated Judge Q&A (2/2): Governance, Security & Equity", [
        ("What does Ed25519 cryptography actually do?", "Acts as an unforgeable digital notary: every agent and the UAE Pass operator signs a SHA-256 JSON-LD receipt, detecting any post-fact tampering."),
        ("Why require UAE Pass even inside safe thresholds?", "In sovereign infrastructure, zero physical switches flip without human accountability; Guardrails label risk tiers while duty directors keep final control."),
        ("How do you prevent operator 'rubber-stamp fatigue'?", "Hard Python caps block unsafe values, and bidirectional sliders force active trade-off review with the operator's UAE Pass ID bound to the receipt."),
        ("How are private keys protected in production?", "Keys move from server memory into agency-isolated HSMs / KMS and the official UAE Pass signing API so logs remain verifiable forever."),
        ("Isn't dynamic Salik pricing during a heatwave unfair to commuters?", "The AI never raises tolls alone: it pairs pricing with a 30\u201340% Metro headway boost, and operators can moderate or uncheck tolls via sliders."),
        ("How do drivers and buildings find out about changes in real time?", "M2M APIs update highway VMS signs, Waze / RTA S'hail routing and OpenADR cooling gateways automatically, keeping indoor AC at 22\u00b0C via thermal storage."),
        ("How do tariffs revert to normal after recovery?", "A TTL sunset loop steps down Salik tolls, Metro headways and cooling shifts in staggered waves once sensors hold Green for 30 minutes."),
    ], 8)
    s13(d)
    assert len(d.slides) == 13, len(d.slides)
    d.prs.save(OUT)
    print("saved", OUT.name, round(OUT.stat().st_size / 1024), "KB,", len(d.slides), "slides; frames:", "real screenshots" if frames else "KPI cards")
    if preview:
        render_preview(d)


# ------------------------------------------------------------------------------------------------
# wireframe preview (same metrics as the fit checker)
# ------------------------------------------------------------------------------------------------
def render_preview(d: Deck):
    PX = 110
    PREVIEW.mkdir(exist_ok=True)
    fc: dict = {}

    def f(size, bold):
        k = (round(size * 2), bold)
        if k not in fc:
            fc[k] = ImageFont.truetype(str(FD / ("segoeuib.ttf" if bold else "segoeui.ttf")), max(6, int(size / 72 * PX)))
        return fc[k]

    def col(h):
        return "#" + h

    for sl in d.slides:
        im = Image.new("RGB", (int(SW * PX), int(SH * PX)), col(BG))
        dr = ImageDraw.Draw(im)
        for it in sl.dl:
            k = it[0]
            if k == "rect":
                _, x, y, w, h, fill, line, r, oval = it
                box = [x * PX, y * PX, (x + w) * PX, (y + h) * PX]
                if oval:
                    dr.ellipse(box, fill=col(fill) if fill else None, outline=col(line) if line else None, width=2)
                else:
                    dr.rounded_rectangle(box, radius=r * PX, fill=col(fill) if fill else None, outline=col(line) if line else None, width=1)
            elif k == "arrow":
                _, x1, y1, x2, y2, c, lw = it
                dr.line([x1 * PX, y1 * PX, x2 * PX, y2 * PX], fill=col(c), width=2)
                dr.polygon([(x2 * PX, y2 * PX), ((x2 - 0.12) * PX, (y2 - 0.07) * PX), ((x2 - 0.12) * PX, (y2 + 0.07) * PX)], fill=col(c))
            elif k == "pic":
                _, x, y, w, h, img = it
                im.paste(img.resize((int(w * PX), int(h * PX))), (int(x * PX), int(y * PX)))
            elif k == "text":
                _, x, y, w, h, laid, color, bold, align, anchor, ml, mt = it
                tot = sum(len(l) * ps * LINE_H / 72 + p.after / 72 for p, ps, l in laid) - laid[-1][0].after / 72
                yy = y + mt + (0 if anchor == "t" else ((h - 2 * mt - tot) / (2 if anchor == "m" else 1)))
                for p, ps, lines in laid:
                    ind = BUL_IND if p.bullet else 0
                    for li, ln in enumerate(lines):
                        lw_ = sum(width_in(wd, ps, b) + width_in(" ", ps, False) for wd, b, c in ln) - width_in(" ", ps, False)
                        al = p.align or align
                        xx = x + ml + ind + (0 if al == "l" else (w - 2 * ml - ind - lw_) / (2 if al == "c" else 1))
                        if p.bullet and li == 0:
                            dr.text(((x + ml + 0.02) * PX, yy * PX), "\u2022", font=f(ps, True), fill=col(p.bcolor or EM))
                        cx = xx
                        for wd, b, c in ln:
                            dr.text((cx * PX, yy * PX), wd, font=f(ps, b), fill=col(c or p.color or color))
                            cx += width_in(wd + " ", ps, b) / 1.03 * 1.03
                        yy += ps * LINE_H / 72
                    yy += p.after / 72
            elif k == "table":
                _, x, y, colw, heights, cells, pad = it
                for r, c, fill, lay, color, bold, align in cells:
                    cx = x + sum(colw[:c])
                    cy = y + sum(heights[:r])
                    dr.rectangle([cx * PX, cy * PX, (cx + colw[c]) * PX, (cy + heights[r]) * PX], fill=col(fill), outline=col(LINE))
                    tot = sum(len(l) * ps * LINE_H / 72 + p.after / 72 for p, ps, l in lay) - lay[-1][0].after / 72
                    yy = cy + (heights[r] - tot) / 2
                    for p, ps, lines in lay:
                        for ln in lines:
                            lw_ = sum(width_in(wd + " ", ps, b) for wd, b, _c in ln)
                            al = p.align or align
                            xx = cx + pad + (0 if al == "l" else (colw[c] - 2 * pad - lw_) / 2)
                            for wd, b, cc in ln:
                                dr.text((xx * PX, yy * PX), wd, font=f(ps, b or bold), fill=col(cc or p.color or color))
                                xx += width_in(wd + " ", ps, b or bold)
                            yy += ps * LINE_H / 72
                        yy += p.after / 72
        im.save(PREVIEW / f"slide{sl.idx:02d}.png")
    print("previews written to", PREVIEW)


if __name__ == "__main__":
    build(preview="preview" in sys.argv)

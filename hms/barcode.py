"""Code 128 (set B) barcodes as inline SVG – for patient wristbands and slips; no external library."""
from markupsafe import Markup

# Bar / space widths of the 107 Code 128 symbols (values 0–102, Start A/B/C, Stop).
PATTERNS = (
    "212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 122132 122231 113222 "
    "123122 123221 223211 221132 221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 212123 212321 "
    "232121 111323 131123 131321 112313 132113 132311 211313 231113 231311 112133 112331 132131 113123 113321 133121 "
    "313121 211331 231131 213113 213311 213131 311123 311321 331121 312113 312311 332111 314111 221411 431111 111224 "
    "111422 121124 121421 141122 141221 112214 112412 122114 122411 142112 142211 241211 221114 413111 241112 134111 "
    "111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 214121 412121 111143 111341 131141 114113 "
    "114311 411113 411311 113141 114131 311141 411131 211412 211214 211232 2331112").split()
START_B, STOP = 104, 106


def code128_values(text):
    """Symbol values for `text` in set B (printable ASCII 32–126), with the check symbol."""
    vals = [START_B] + [ord(ch) - 32 for ch in text]
    if any(not 0 <= v <= 94 for v in vals[1:]):
        raise ValueError("Code 128 B takes printable ASCII only")
    check = (vals[0] + sum(i * v for i, v in enumerate(vals[1:], 1))) % 103
    return vals + [check, STOP]


def code128_svg(text, height=40, module=1.0, label=False):
    """An SVG barcode (Markup) for `text`; `module` is the narrowest bar width in px, 10 modules quiet zone each side."""
    text = str(text or "")
    bars, x = [], 10.0
    for v in code128_values(text):
        for i, w in enumerate(PATTERNS[v]):
            w = int(w)
            if i % 2 == 0:  # even positions are bars, odd are spaces
                bars.append(f'<rect x="{x * module:g}" y="0" width="{w * module:g}" height="{height}"/>')
            x += w
    width = (x + 10) * module
    total_h = height + (14 if label else 0)
    caption = (f'<text x="{width / 2:g}" y="{height + 12}" text-anchor="middle" font-family="monospace" '
               f'font-size="11">{Markup.escape(text)}</text>') if label else ""
    return Markup(f'<svg class="barcode" xmlns="http://www.w3.org/2000/svg" width="{width:g}" height="{total_h}" '
                  f'viewBox="0 0 {width:g} {total_h}" role="img" aria-label="Barcode {Markup.escape(text)}">'
                  f'<rect width="100%" height="100%" fill="#fff"/><g fill="#000">{"".join(bars)}</g>{caption}</svg>')

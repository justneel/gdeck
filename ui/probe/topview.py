"""Top-view drawing shared by the Probe screen's pictures (corner picker, stock-rotation edge),
in the same style as the confirmation's 3D animation (ui/probe/anim.py): the stock is wood with
grain when a probe block is used (it needn't conduct) and brushed metal when probing directly on
it (it must); the block is aluminium, overhangs the stock's edge by its lip (the stock's edge
under it dashed) and has the circle engraved where the bit touches down. Cairo only, no GTK.
"""
import math

WOOD, WOOD_EDGE, GRAIN = (0.42, 0.33, 0.22), (0.62, 0.5, 0.33), (0.27, 0.19, 0.11)
METAL, METAL_EDGE = (0.55, 0.58, 0.62), (0.72, 0.75, 0.79)
BLOCK, BLOCK_EDGE = (0.78, 0.81, 0.84), (0.92, 0.94, 0.96)
OVERHANG = 0.10        # the lip's overhang, as a share of the block's size (display only)


def stock(cr, x0, y0, pw, ph, metal):
    """The stock seen from above: fill, grain or brushed lines along X, outline."""
    cr.set_source_rgb(*(METAL if metal else WOOD))
    cr.rectangle(x0, y0, pw, ph)
    cr.fill()
    cr.save()
    cr.rectangle(x0, y0, pw, ph)
    cr.clip()
    step = 5.0 if metal else 9.0
    n = max(int(pw / 8), 8)
    i = 0
    y = y0 + step / 2
    while y < y0 + ph:
        if metal:
            cr.set_source_rgba(1, 1, 1, 0.05 + 0.06 * ((i * 7) % 5) / 4)
            cr.set_line_width(1)
        else:
            cr.set_source_rgba(*GRAIN, 0.35 + 0.35 * ((i * 5) % 7) / 6)
            cr.set_line_width(1.2 + ((i * 3) % 4) * 0.5)
        for j in range(n + 1):
            x = x0 + pw * j / n
            wob = 0.0 if metal else (3.0 * math.sin(x / 38.0 + i * 1.7) +
                                     1.3 * math.sin(x / 15.0 + i * 0.9))
            (cr.move_to if j == 0 else cr.line_to)(x, y + wob)
        cr.stroke()
        y += step
        i += 1
    cr.restore()
    cr.set_source_rgb(*(METAL_EDGE if metal else WOOD_EDGE))
    cr.set_line_width(3)
    cr.rectangle(x0, y0, pw, ph)
    cr.stroke()


def block(cr, bx, by, bw, bh, out=(), engrave=None, stock_color=WOOD):
    """The probe block over (bx, by, bw, bh) on the stock. out: the screen directions
    ((-1, 0) left, (1, 0) right, (0, -1) up, (0, 1) down) of the stock edges it hooks over; it
    overhangs each by its lip, and that edge, hidden under it, is drawn dashed. engrave: (x, y)
    of the circle engraved where the bit touches down, or None."""
    ov = OVERHANG * min(bw, bh)
    x0, y0, x1, y1 = bx, by, bx + bw, by + bh
    for dx, dy in out:
        x0, x1 = (x0 - ov if dx < 0 else x0), (x1 + ov if dx > 0 else x1)
        y0, y1 = (y0 - ov if dy < 0 else y0), (y1 + ov if dy > 0 else y1)
    cr.set_source_rgb(*BLOCK)
    cr.rectangle(x0, y0, x1 - x0, y1 - y0)
    cr.fill_preserve()
    cr.set_source_rgb(*BLOCK_EDGE)
    cr.set_line_width(2)
    cr.stroke()
    # the stock's edges under the block, dashed
    cr.set_source_rgb(*stock_color)
    cr.set_line_width(2.5)
    cr.set_dash([7, 5])
    for dx, dy in out:
        if dx:
            ex = bx if dx < 0 else bx + bw
            cr.move_to(ex, y0)
            cr.line_to(ex, y1)
        else:
            ey = by if dy < 0 else by + bh
            cr.move_to(x0, ey)
            cr.line_to(x1, ey)
    cr.stroke()
    cr.set_dash([])
    if engrave:
        r = max(min(bw, bh) * 0.24, 19.0)               # wider than the bit dot (12)
        ex, ey = engrave
        cr.set_source_rgb(0.97, 0.98, 1.0)             # the light lip of the groove
        cr.set_line_width(2)
        cr.arc(ex + 1, ey + 1.5, r, 0, 2 * math.pi)
        cr.stroke()
        cr.set_source_rgb(0.35, 0.38, 0.42)            # the groove
        cr.set_line_width(3.5)
        cr.arc(ex, ey, r, 0, 2 * math.pi)
        cr.stroke()

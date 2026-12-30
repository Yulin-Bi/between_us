"""
Mango Retro CRT TV Enclosure — V2 (Screwless Snap-Fit & Real-Hardware Calibrated)
=================================================================================
100% parametric Build123d assembly grounded in factory DXFs (top(1).dxf, 底面图.dxf),
component datasheets, AND live V1 3D-print dry-fit measurements:
  - V2 Calibration: Shifted PCB seating (+0.6mm for real LCD foam tape) and
    SWITCH_AXIS_Y (+1.18mm -> 11.00mm) so ALL 3 buttons (2 top + 1 side) hit dead-center!
  - V2 Zero-Screw PCB Mount: 2 tapered Ø1.70mm alignment pins on right PCB holes
    + left top/bottom snap-retention clips (zero screws needed, 3-second install!).
  - V2 Zero-Screw Rear Cover: Removed all 4 mid-air corner screw bosses (cleaner FDM
    print!) and replaced with 4 integral top/bottom cantilever snap-fit clips + bottom
    thumbnail pry notch.
  - V2 Support-Free Side Sleeve: Added 45-deg self-supporting triangular gusset under
    right button guide sleeve so 01_tv_cabinet_body prints cleanly front-down!

Coordinate System (Standing Upright on Desk):
  X: Left (-) to Right (+), centered on TV cabinet (TV_W = 88 mm -> [-44, +44])
  Y: Front (-) to Back (+), Y = 0 is front face of TV cabinet body
  Z: Bottom (-) to Top (+), Z = 0 is desk surface (legs sit on Z = 0..11 mm)
"""

import math
import os
from build123d import *

# =============================================================================
# 1. PARAMETRIC DIMENSIONS (all in mm — tweak any value cleanly here)
# =============================================================================
INCLUDE_ELECTRONICS_MOCKUP = False
RUN_ELECTRONICS_FIT_AUDIT = True
EXPORT_BED_ORIENTED_STLS = True
BED_STL_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)) if "__file__" in dir() else ".",
    "printable_stls",
)

# Overall TV Shell
TV_W = 88.0          # Outer width (X: -44 .. +44)
TV_H = 58.0          # Outer body height (Z: LEG_H .. LEG_H + TV_H)
TV_FRONT_D = 32.0    # Main cabinet body depth (Y: 0 .. 32)
TV_REAR_D = 14.0     # Tapered CRT rear cover depth (Y: 32 .. 46)
WALL = 2.8           # Nominal FDM shell wall thickness (outer rabbet wall = 1.4mm!)
RABBET_STEP = 1.4    # Stepped lip overlap
CORNER_R = 5.2       # Outer retro rounded corner radius
LEG_H = 11.0         # Splayed mid-century leg height (Z: 0 .. 11)
FDM_CLEAR = 0.25     # Standard FDM sliding/snap clearance per side
BEZEL_CLEAR = 0.20   # Slightly snugger press-fit clearance for front bezel

# Board & LCD Coordinate Mapping (PCB local [0..40, 0..40] -> World X, Z)
PCB_W = 40.0
PCB_H = 40.0
PCB_T = 1.60
PCB_OX = -15.0       # World X of PCB_X = 0  (PCB spans X: -15 .. +25)
PCB_OZ = LEG_H + (TV_H - PCB_H) / 2.0  # World Z of PCB_Y = 0 (= 20.0 -> Z: 20 .. 60)

# Front-to-Back (Y) Stack — V2 Calibrated from Live Dry-Fit Photos!
BEZEL_PROTRUSION = 1.6   # Front bezel proud of Y=0 (Y: -1.6 .. +2.2)
LCD_T = 2.12
LCD_TAPE_T = 0.90        # V2: realistic double-sided foam tape + glass cushion
LCD_FRONT_Y = 3.80       # 0.20mm cushion behind bezel inner lip (Y=3.60)
PCB_FRONT_Y = LCD_FRONT_Y + LCD_T + LCD_TAPE_T  # 6.82 mm
PCB_BACK_Y = PCB_FRONT_Y + PCB_T                # 8.42 mm
SWITCH_AXIS_Y = PCB_BACK_Y + 2.58               # 11.00 mm (V2: +1.18mm shift from V1 9.82!)
USBC_AXIS_Y = PCB_BACK_Y + 1.60                 # 10.02 mm

# Exact DXF Feature Coordinates (World X, Z)
PCB_HOLES = [
    (PCB_OX + 2.0, PCB_OZ + 2.0),
    (PCB_OX + 38.0, PCB_OZ + 2.0),
    (PCB_OX + 2.0, PCB_OZ + 38.0),
    (PCB_OX + 38.0, PCB_OZ + 38.0),
]
VOL_UP_X = PCB_OX + 9.00          # -6.00 mm
VOL_DN_X = PCB_OX + 31.00         # +16.00 mm
TOP_SW_TIP_Z = PCB_OZ + 41.01     # 61.01 mm
SIDE_SW_Z = PCB_OZ + 22.85        # 42.85 mm
SIDE_SW_TIP_X = PCB_OX + 40.93    # +25.93 mm
USBC_X = PCB_OX + 20.00           # +5.00 mm
USBC_TIP_Z = PCB_OZ - 1.37        # 18.63 mm

# 2.0" Landscape LCD (T200H7-C14-05)
LCD_MOD_W = 47.80
LCD_MOD_H = 34.60
LCD_MOD_X0 = PCB_OX - 12.40       # -27.40 mm
LCD_MOD_X1 = LCD_MOD_X0 + LCD_MOD_W  # +20.40 mm
LCD_MOD_CX = 0.5 * (LCD_MOD_X0 + LCD_MOD_X1)  # -3.50 mm
LCD_MOD_CZ = PCB_OZ + 20.00       # 40.00 mm

LCD_AA_W = 40.80
LCD_AA_H = 30.60
LCD_AA_X0 = LCD_MOD_X0 + 1.81     # -25.59 mm
LCD_AA_X1 = LCD_AA_X0 + LCD_AA_W  # +15.21 mm
LCD_AA_CX = 0.5 * (LCD_AA_X0 + LCD_AA_X1)  # -5.19 mm
LCD_AA_CZ = LCD_MOD_CZ            # 40.00 mm

# Bezel Viewport Window (hides right blue flex border cleanly!)
WIN_W = LCD_AA_W + 0.60           # 41.40 mm
WIN_H = LCD_AA_H + 0.60           # 31.20 mm

# GC0308 Camera (kept at natural left position so zero cable strain, 0.8mm clear of LCD edge!)
CAM_X = PCB_OX - 19.20            # -34.20 mm
CAM_Z = LCD_AA_CZ                 # 40.00 mm
CAM_BODY = 8.40                   # 8.0 + 0.4 clearance
CAM_LENS_D = 7.20                 # 6.7 + 0.5 clearance

# Front-Right Retro Control Panel
CTRL_CX = 30.20                   # X center of knobs & grille
KNOB_D = 12.60                    # Vintage chunky dial diameter
KNOB_Z_TOP = 50.50
KNOB_Z_MID = 36.00
MIC_X = 30.20
MIC_Z = 24.50                     # Isolated pinhole below lower knob
MIC_BOOT_D = 4.90                 # 4.5 + 0.4 clearance

# Cabinet vertical bounds
CAB_Z0 = LEG_H                    # 11.00 mm
CAB_Z1 = LEG_H + TV_H             # 69.00 mm
CAB_CZ = 0.5 * (CAB_Z0 + CAB_Z1)  # 40.00 mm

# V2 Screwless Rear Cover Cantilever Snap-Fit Positions (2 top + 2 bottom, symmetric!)
# Cleanly clear of buttons (X=-6,+16), USB-C (X=-3..+13), antennas (Y<=24.8), and leg pads (|X|>=26.3)!
SNAP_XS = (-20.0, 20.0)
SNAP_POCKET_Y0 = 26.6             # Rear catch pocket Y span inside cabinet wall
SNAP_POCKET_Y1 = 29.4
SNAP_POCKET_W = 8.4
SNAP_POCKET_DEPTH = 1.0           # Leaves 2.8 - 1.0 = 1.8mm outer wall (> 1.2mm FDM min!)

# Leg mounting positions (4 corners on bottom of cabinet; rear ly=22.0 clears 3.5mm rear lip!)
LEG_POS = [
    (-TV_W/2 + 12.5,  8.5),
    ( TV_W/2 - 12.5,  8.5),
    (-TV_W/2 + 12.5, 22.0),
    ( TV_W/2 - 12.5, 22.0),
]

# Top antenna socket positions (wide Ø10.4mm flat pad clears top buttons & rear snaps!)
ANT_LEFT_X = -25.0
ANT_RIGHT_X = 29.0
ANT_Y = 19.5

# Rear interlocking lip depth (deepened to 3.5mm for large lap-joint bonding surface!)
REAR_LIP_DEPTH = 3.5

# Button plunger dimensions
TOP_BTN_CAP_W = 8.0
TOP_BTN_CAP_D = 5.4
TOP_BTN_SHAFT_D = 4.0
TOP_BTN_HOLE_D = TOP_BTN_SHAFT_D + 2 * 0.30   # 4.6 mm

SIDE_BTN_CAP_D = 8.4
SIDE_BTN_SHAFT_D = 4.0
SIDE_BTN_HOLE_D = SIDE_BTN_SHAFT_D + 2 * 0.30  # 4.6 mm


def rounded_rect_solid(w, h, depth, radius, cx=0.0, cy=0.0, cz=0.0):
    """Create a rounded-rectangle prism centered at (cx, cz) extruded along +Y from cy to cy+depth."""
    with BuildPart() as bp:
        with BuildSketch(Plane.XZ.offset(-cy)):
            with Locations((cx, cz)):
                RectangleRounded(w, h, radius)
        extrude(amount=-depth)
    return bp.part


# =============================================================================
# 2. PART 0: MAIN TV CABINET BODY (V2: Screwless, Support-Free Internal Layout!)
# =============================================================================
def build_cabinet_body():
    outer = rounded_rect_solid(TV_W, TV_H, TV_FRONT_D, CORNER_R, 0.0, 0.0, CAB_CZ)

    # Inner hollow cavity
    inner_w = TV_W - 2 * WALL
    inner_h = TV_H - 2 * WALL
    inner_r = max(1.6, CORNER_R - WALL)
    cavity = rounded_rect_solid(inner_w, inner_h, TV_FRONT_D + 2.0, inner_r, 0.0, -1.0, CAB_CZ)
    body = outer - cavity

    # Front bezel seating rabbet step (leaves 1.4mm outer rim)
    rab_w = inner_w + 2 * RABBET_STEP
    rab_h = inner_h + 2 * RABBET_STEP
    rab_r = max(1.8, CORNER_R - (WALL - RABBET_STEP))
    rabbet_front = rounded_rect_solid(rab_w, rab_h, 2.4, rab_r, 0.0, -0.2, CAB_CZ)
    body = body - rabbet_front

    # V2.1 Wide Front Bonding Flange (Y = 2.2 .. 4.4mm): enlarges flat front mating surface ~3x (>1050 mm^2)
    # so bezel glues OR press-fits rock-solid, with clean cutouts for LCD/camera/knobs/grille!
    flange_slab = rounded_rect_solid(inner_w + 0.8, inner_h + 0.8, 2.2, inner_r, 0.0, 2.2, CAB_CZ)
    # Cut central clearance window (clears camera [-40.2,-28.2], LCD, bezel hood, knob & mic bosses)
    main_cut = Pos(-1.8, 3.3, CAB_CZ) * Box(77.6, 3.0, 43.0)     # X: [-40.6, +37.0], Z: [18.5, 61.5]
    # Extra lower clearance under right speaker grille slots (X: [22.5, 37.2], Z: [15.0, 20.0])
    grille_cut = Pos(29.85, 3.3, 17.5) * Box(14.7, 3.0, 5.2)
    body = body + (flange_slab - main_cut - grille_cut)

    # Rear cover seating rabbet step (deepened to REAR_LIP_DEPTH = 3.5mm for large lap-joint area!)
    rabbet_rear = rounded_rect_solid(rab_w, rab_h, REAR_LIP_DEPTH + 0.2, rab_r, 0.0, TV_FRONT_D - REAR_LIP_DEPTH, CAB_CZ)
    body = body - rabbet_rear

    # 1. V2 Screwless Rear Cover Snap-Fit Catch Pockets (2 top + 2 bottom, cleanly ahead of 3.5mm rear rabbet!)
    snap_y0 = TV_FRONT_D - REAR_LIP_DEPTH - 3.0  # 25.5 mm
    snap_y1 = TV_FRONT_D - REAR_LIP_DEPTH - 0.3  # 28.2 mm
    for sx in SNAP_XS:
        top_p = Pos(sx, 0.5*(snap_y0 + snap_y1), CAB_Z1 - WALL + SNAP_POCKET_DEPTH/2 - 0.1) * Box(
            SNAP_POCKET_W, snap_y1 - snap_y0, SNAP_POCKET_DEPTH + 0.2
        )
        bot_p = Pos(sx, 0.5*(snap_y0 + snap_y1), CAB_Z0 + WALL - SNAP_POCKET_DEPTH/2 + 0.1) * Box(
            SNAP_POCKET_W, snap_y1 - snap_y0, SNAP_POCKET_DEPTH + 0.2
        )
        body = body - top_p - bot_p

    # 2. V2 Screwless PCB Mounting System:
    #    - Right 2 corners (X=+23.0, Z=22.0 & 58.0): tapered Ø1.70mm alignment pins protruding
    #      +2.4mm behind PCB_FRONT_Y so PCB drops straight on with zero screws!
    #    - Left top/bottom ledges (X=-13.0, Z<=22.0 & Z>=58.0): front stop at Y=PCB_FRONT_Y +
    #      outer cradle wall + gentle 0.5mm retaining lip behind PCB_BACK_Y!
    #    - Anchored cleanly forward to Y = 2.40 (right behind front rabbet step -> minimal overhang!)
    flange_y0 = 2.40
    flange_y1 = PCB_FRONT_Y  # 6.82 mm
    flange_d = flange_y1 - flange_y0  # 4.42 mm
    for hx, hz in PCB_HOLES:
        is_top = hz > CAB_CZ
        if hx > 0:
            # Right two screwless seating pedestals + tapered Ø1.70mm alignment pins (clear of LCD!)
            rib_z0 = hz if is_top else (CAB_Z0 + WALL - 0.8)
            rib_z1 = (CAB_Z1 - WALL + 0.8) if is_top else hz
            rib = Pos(hx, flange_y0 + flange_d/2, (rib_z0 + rib_z1)/2) * Box(4.6, flange_d, abs(rib_z1 - rib_z0))
            boss = Pos(hx, flange_y0 + flange_d/2, hz) * Rot(90, 0, 0) * Cylinder(radius=2.3, height=flange_d)
            # Smooth tapered alignment pin (Ø1.70mm base -> Ø1.30mm chamfered tip, fits Ø2.10mm PCB hole!)
            pin_h = 2.4
            with BuildPart() as pin_bp:
                with BuildSketch(Plane.XZ.offset(-(flange_y1 - 0.2))):
                    with Locations((hx, hz)):
                        Circle(radius=0.85)
                with BuildSketch(Plane.XZ.offset(-(flange_y1 + pin_h - 0.5))):
                    with Locations((hx, hz)):
                        Circle(radius=0.82)
                with BuildSketch(Plane.XZ.offset(-(flange_y1 + pin_h))):
                    with Locations((hx, hz)):
                        Circle(radius=0.60)
                loft(ruled=True)
            body = body + rib + boss + pin_bp.part
        else:
            # Left top/bottom PCB seating ledges (strictly outside LCD Z=[22.7, 57.3]: Z<=22.0 or Z>=58.0!)
            # Start at Y = 3.70 so it clears bezel hood_block (ends at Y=3.60)
            l_y0 = 3.70
            l_d = flange_y1 - l_y0
            pad_z0 = 58.0 if is_top else (CAB_Z0 + WALL - 0.8)
            pad_z1 = (CAB_Z1 - WALL + 0.8) if is_top else 22.0
            stop_rib = Pos(hx, l_y0 + l_d/2, (pad_z0 + pad_z1)/2) * Box(5.4, l_d, abs(pad_z1 - pad_z0))
            # Outer Z alignment clip wall (Z = 60.2..62.2 / 17.8..19.8, Y = 6.6..9.8)
            clip_z = 61.2 if is_top else 18.8
            clip_wall = Pos(hx, PCB_FRONT_Y + 1.5, clip_z) * Box(5.4, 3.2, 2.0)
            # Gentle 0.45mm compliant PCB snap nub just behind PCB_BACK_Y (Y = 8.75..9.85, clears PCB!)
            nub_z = 59.95 if is_top else 20.05
            nub = Pos(hx, PCB_BACK_Y + 0.85, nub_z) * Box(4.0, 1.0, 0.70)
            body = body + stop_rib + clip_wall + nub

    # 3. Top Button Guide Sleeves (V2: Y = SWITCH_AXIS_Y = 11.00 mm!)
    sleeve_z0 = TOP_SW_TIP_Z + 2.2   # 63.21 mm
    sleeve_z1 = CAB_Z1 - WALL + 0.8  # 67.0 mm
    for bx in (VOL_UP_X, VOL_DN_X):
        sleeve_ext = Pos(bx, SWITCH_AXIS_Y, (sleeve_z0 + sleeve_z1)/2) * Cylinder(radius=3.9, height=sleeve_z1 - sleeve_z0)
        # 45-deg self-supporting gusset toward front (-Y) so top sleeves print cleanly without drooping!
        gus_y0 = 2.4
        gus_y1 = SWITCH_AXIS_Y
        with BuildPart() as tg_bp:
            with BuildSketch(Plane.YZ.offset(bx)):
                with BuildLine():
                    Polyline((gus_y0, sleeve_z1), (gus_y1, sleeve_z1), (gus_y1, sleeve_z0), close=True)
                make_face()
            extrude(amount=2.8, both=True)
        body = body + sleeve_ext + tg_bp.part
        bore = Pos(bx, SWITCH_AXIS_Y, CAB_Z1 - 2.0) * Cylinder(radius=TOP_BTN_HOLE_D/2, height=14.0)
        body = body - bore

    # 4. Right-Side Button Guide Sleeve (V2: Y = SWITCH_AXIS_Y = 11.00 mm + 45-deg print support rib!)
    r_sleeve_x0 = 32.0
    r_sleeve_x1 = TV_W/2 - WALL + 0.8
    r_sleeve = Pos((r_sleeve_x0 + r_sleeve_x1)/2, SWITCH_AXIS_Y, SIDE_SW_Z) * Rot(0, 90, 0) * Cylinder(radius=3.9, height=r_sleeve_x1 - r_sleeve_x0)
    # 45-deg self-supporting triangular print gusset from sleeve underside toward front wall (-Y)!
    # Keeps X >= 32.2 so captive button flange at X = 32.0 seats completely flat!
    with BuildPart() as rg_bp:
        with BuildSketch(Plane.XY.offset(SIDE_SW_Z)):
            with BuildLine():
                Polyline((r_sleeve_x1, 2.4), (r_sleeve_x1, SWITCH_AXIS_Y), (r_sleeve_x0 + 0.4, SWITCH_AXIS_Y), close=True)
            make_face()
        extrude(amount=1.8, both=True)
    r_bore = Pos(TV_W/2 - 5.0, SWITCH_AXIS_Y, SIDE_SW_Z) * Rot(0, 90, 0) * Cylinder(radius=SIDE_BTN_HOLE_D/2, height=26.0)
    body = body + r_sleeve + rg_bp.part - r_bore

    # 5. Bottom USB-C Pass-Through Bay (kept generous 16.0 x 9.6 mm, shifted cleanly with PCB Y!)
    with BuildPart() as usbc_cut_bp:
        with BuildSketch(Plane.XY.offset(CAB_Z0 - 1.0)):
            with Locations((USBC_X, USBC_AXIS_Y)):
                RectangleRounded(16.0, 9.6, 3.2)
        extrude(amount=WALL + 2.5)
    body = body - usbc_cut_bp.part

    # 6. Top Rabbit-Ear Antenna Mounting Bosses & Deeper Sockets (V2.1: Ø5.0x3.9mm socket, Ø12.4mm inner boss!)
    for ax in (ANT_LEFT_X, ANT_RIGHT_X):
        ant_pad = Pos(ax, ANT_Y, CAB_Z1 - WALL/2 - 1.3) * Cylinder(radius=6.2, height=WALL + 2.6)
        ant_sock = Pos(ax, ANT_Y, CAB_Z1 - 1.9) * Cylinder(radius=2.50, height=4.0)  # Ø5.0 x 3.9mm deep socket
        body = body + ant_pad - ant_sock

    # 7. Bottom Splayed Leg Sockets (V2.1: Ø6.0x3.5mm deep socket, Ø12.4mm inner boss!)
    for lx, ly in LEG_POS:
        leg_pad = Pos(lx, ly, CAB_Z0 + WALL/2 + 1.2) * Cylinder(radius=6.2, height=WALL + 2.4)
        leg_sock = Pos(lx, ly, CAB_Z0 + 1.7) * Cylinder(radius=3.00, height=3.6)  # Ø6.0 x 3.5mm deep socket
        body = body + leg_pad - leg_sock

    # 8. Side Acoustic / Cooling Louver Slots on Right Rear Side (Y = 17..27)
    for i in range(4):
        sz = 22.0 + i * 3.8
        slot = Pos(TV_W/2 - WALL/2, 22.5, sz) * Box(WALL + 2.0, 10.0, 1.8)
        body = body - slot

    return body


# =============================================================================
# 3. PART 1: RECESSED CRT FRONT BEZEL PLATE (Contrasting Warm Charcoal)
# =============================================================================
def build_front_bezel():
    inner_w = TV_W - 2 * WALL
    inner_h = TV_H - 2 * WALL
    rab_w = inner_w + 2 * RABBET_STEP
    rab_h = inner_h + 2 * RABBET_STEP
    rab_r = max(1.8, CORNER_R - (WALL - RABBET_STEP))

    bezel_w = rab_w - 2 * BEZEL_CLEAR   # 84.8 mm (snug press-fit!)
    bezel_h = rab_h - 2 * BEZEL_CLEAR   # 54.8 mm
    bezel_r = max(1.5, rab_r - BEZEL_CLEAR)

    bezel = rounded_rect_solid(bezel_w, bezel_h, BEZEL_PROTRUSION + 2.2, bezel_r, 0.0, -BEZEL_PROTRUSION, CAB_CZ)

    # Inner CRT Hood Backing Frame (Y: 2.0 .. 3.6, clears left PCB ribs at Y=3.70!)
    hood_w = WIN_W + 6.4
    hood_h = WIN_H + 4.4
    hood_block = rounded_rect_solid(hood_w, hood_h, 1.6, 3.0, LCD_AA_CX, 2.0, LCD_AA_CZ)
    bezel = bezel + hood_block

    # Rear Reinforcement Bosses behind the 2 Knob Pin Sockets (V2.1: Ø9.6mm for deeper Ø5.2mm socket!)
    for kz in (KNOB_Z_TOP, KNOB_Z_MID):
        kboss = Pos(CTRL_CX, 3.0, kz) * Rot(90, 0, 0) * Cylinder(radius=4.8, height=2.8)
        bezel = bezel + kboss

    # Cut CRT Screen Viewport with Authentic 45-deg Inward Retro CRT Bevel!
    bevel_expand = 3.4
    with BuildPart() as win_cut_bp:
        with BuildSketch(Plane.XZ.offset(BEZEL_PROTRUSION + 0.2)):
            with Locations((LCD_AA_CX, LCD_AA_CZ)):
                RectangleRounded(WIN_W + bevel_expand, WIN_H + bevel_expand, 4.2)
        with BuildSketch(Plane.XZ.offset(-2.0)):
            with Locations((LCD_AA_CX, LCD_AA_CZ)):
                RectangleRounded(WIN_W, WIN_H, 2.2)
        loft()
        with BuildSketch(Plane.XZ.offset(-1.9)):
            with Locations((LCD_AA_CX, LCD_AA_CZ)):
                RectangleRounded(WIN_W, WIN_H, 2.2)
        extrude(amount=-2.2)
    bezel = bezel - win_cut_bp.part

    # GC0308 Camera Housing Pocket + 130-deg Wide-Angle Chamfered Iris Ring!
    cam_wall = 1.8
    cam_outer = Pos(CAM_X, 4.0, CAM_Z) * Box(CAM_BODY + 2*cam_wall, 4.4, CAM_BODY + 2*cam_wall)
    cam_pocket = Pos(CAM_X, 4.4, CAM_Z) * Box(CAM_BODY, 4.0, CAM_BODY)
    cam_bore = Pos(CAM_X, 1.0, CAM_Z) * Rot(90, 0, 0) * Cylinder(radius=CAM_LENS_D/2, height=6.4)
    with BuildPart() as cam_cone_bp:
        with BuildSketch(Plane.XZ.offset(BEZEL_PROTRUSION + 0.2)):
            with Locations((CAM_X, CAM_Z)):
                Circle(radius=CAM_LENS_D/2 + 2.8)
        with BuildSketch(Plane.XZ.offset(-0.8)):
            with Locations((CAM_X, CAM_Z)):
                Circle(radius=CAM_LENS_D/2)
        loft()
    bezel = bezel + cam_outer - cam_pocket - cam_bore - cam_cone_bp.part

    # Right Control Panel: 2 Recessed Circular Sockets for Decorative Knobs (V2.1: Ø5.2x3.1mm deep socket!)
    for kz in (KNOB_Z_TOP, KNOB_Z_MID):
        ring = Pos(CTRL_CX, -BEZEL_PROTRUSION + 0.2, kz) * Rot(90, 0, 0) * Cylinder(radius=KNOB_D/2 + 0.4, height=0.6)
        pin_sock = Pos(CTRL_CX, 0.45, kz) * Rot(90, 0, 0) * Cylinder(radius=2.6, height=3.1)
        bezel = bezel - ring - pin_sock

    # Dedicated Front Acoustic Microphone Seat (Ø4.5x1.6mm silicone boot) + Ø2.2mm pinhole
    mic_boss = Pos(MIC_X, 3.0, MIC_Z) * Rot(90, 0, 0) * Cylinder(radius=MIC_BOOT_D/2 + 1.8, height=2.4)
    mic_pocket = Pos(MIC_X, 3.2, MIC_Z) * Rot(90, 0, 0) * Cylinder(radius=MIC_BOOT_D/2, height=2.2)
    mic_pinhole = Pos(MIC_X, 0.0, MIC_Z) * Rot(90, 0, 0) * Cylinder(radius=1.1, height=6.4)
    bezel = bezel + mic_boss - mic_pocket - mic_pinhole

    # Vintage Horizontal Speaker Grille Louver Slots
    for i in range(3):
        gz = 16.5 + i * 2.4
        gslot = Pos(CTRL_CX, 0.3, gz) * Box(12.8, 4.8, 1.1)
        bezel = bezel - gslot

    # Retro Accent Divider Trim Line between Screen & Right Control Panel
    divider = Pos(19.6, -BEZEL_PROTRUSION + 0.25, CAB_CZ) * Box(0.8, 0.7, bezel_h - 8.0)
    bezel = bezel - divider

    return bezel


# =============================================================================
# 4. PART 2: TAPERED CRT REAR COVER (V2: Screwless 4-Point Cantilever Snap-Fit!)
# =============================================================================
def build_rear_cover():
    inner_w = TV_W - 2 * WALL
    inner_h = TV_H - 2 * WALL
    rab_w = inner_w + 2 * RABBET_STEP
    rab_h = inner_h + 2 * RABBET_STEP
    rab_r = max(1.8, CORNER_R - (WALL - RABBET_STEP))

    lip_w = rab_w - 2 * FDM_CLEAR   # 84.7 mm
    lip_h = rab_h - 2 * FDM_CLEAR   # 54.7 mm
    lip_r = max(1.5, rab_r - FDM_CLEAR)
    lip_wall = 1.6

    # Outer classic CRT tapered back shell (ruled=True -> zero B-spline bulge!)
    with BuildPart() as rear_outer_bp:
        with BuildSketch(Plane.XZ.offset(-TV_FRONT_D)):
            with Locations((0.0, CAB_CZ)):
                RectangleRounded(TV_W, TV_H, CORNER_R)
        with BuildSketch(Plane.XZ.offset(-(TV_FRONT_D + 3.0))):
            with Locations((0.0, CAB_CZ)):
                RectangleRounded(TV_W, TV_H, CORNER_R)
        with BuildSketch(Plane.XZ.offset(-(TV_FRONT_D + TV_REAR_D))):
            with Locations((0.0, CAB_CZ)):
                RectangleRounded(TV_W - 14.0, TV_H - 13.0, 4.5)
        loft(ruled=True)

    # Hollow out interior keeping WALL = 2.8mm thick
    with BuildPart() as rear_inner_bp:
        with BuildSketch(Plane.XZ.offset(-(TV_FRONT_D - 0.5))):
            with Locations((0.0, CAB_CZ)):
                RectangleRounded(TV_W - 2*WALL, TV_H - 2*WALL, max(1.6, CORNER_R - WALL))
        with BuildSketch(Plane.XZ.offset(-(TV_FRONT_D + 3.0))):
            with Locations((0.0, CAB_CZ)):
                RectangleRounded(TV_W - 2*WALL, TV_H - 2*WALL, max(1.6, CORNER_R - WALL))
        with BuildSketch(Plane.XZ.offset(-(TV_FRONT_D + TV_REAR_D - WALL))):
            with Locations((0.0, CAB_CZ)):
                RectangleRounded(TV_W - 14.0 - 2*WALL, TV_H - 13.0 - 2*WALL, 2.5)
        loft(ruled=True)

    rear = rear_outer_bp.part - rear_inner_bp.part

    # Interlocking alignment lip (V2.1: deepened to 3.3mm -> Y = 28.7 .. 32.4 for big glue/lap surface!)
    lip_insert = REAR_LIP_DEPTH - 0.2  # 3.3 mm
    lip_outer = rounded_rect_solid(lip_w, lip_h, lip_insert + 0.4, lip_r, 0.0, TV_FRONT_D - lip_insert, CAB_CZ)
    lip_inner = rounded_rect_solid(lip_w - 2*lip_wall, lip_h - 2*lip_wall, lip_insert + 1.2, max(1.2, lip_r - lip_wall), 0.0, TV_FRONT_D - lip_insert - 0.4, CAB_CZ)
    rear = rear + (lip_outer - lip_inner)

    # V2.1: 4 Integral Cantilever Snap-Fit Arms aligned with shifted pockets (Y = 25.5 .. 28.2!)
    snap_y0 = TV_FRONT_D - REAR_LIP_DEPTH - 3.0  # 25.5 mm
    snap_y1 = TV_FRONT_D - REAR_LIP_DEPTH - 0.3  # 28.2 mm
    arm_w = SNAP_POCKET_W - 0.8   # 7.6 mm
    arm_t = 1.5
    arm_y0 = snap_y0 + 0.2        # 25.7 mm
    arm_y1 = TV_FRONT_D + 1.2     # 33.2 mm
    hook_y0 = snap_y0 + 0.3       # 25.8 mm
    hook_y1 = snap_y1 - 0.3       # 27.9 mm
    hook_h = 0.80

    for sx in SNAP_XS:
        # Top cantilever arm (outer face at Z = CAB_Z1 - WALL - 0.30 = 65.90, hook reaches 66.70 inside 67.20 pocket)
        z_top_out = CAB_Z1 - WALL - 0.30
        top_arm = Pos(sx, 0.5*(arm_y0 + arm_y1), z_top_out - arm_t/2) * Box(arm_w, arm_y1 - arm_y0, arm_t)
        # Beveled snap barb (lead-in ramp toward -Y so it slides smoothly in and locks crisply!)
        with BuildPart() as top_hook_bp:
            with BuildSketch(Plane.YZ.offset(sx)):
                with BuildLine():
                    Polyline(
                        (hook_y0, z_top_out - 0.1),
                        (hook_y0 + 1.0, z_top_out + hook_h),
                        (hook_y1, z_top_out + hook_h),
                        (hook_y1, z_top_out - 0.1),
                        close=True,
                    )
                make_face()
            extrude(amount=arm_w/2, both=True)

        # Bottom cantilever arm (outer face at Z = CAB_Z0 + WALL + 0.30 = 14.10, hook reaches 13.30 inside 12.80 pocket)
        z_bot_out = CAB_Z0 + WALL + 0.30
        bot_arm = Pos(sx, 0.5*(arm_y0 + arm_y1), z_bot_out + arm_t/2) * Box(arm_w, arm_y1 - arm_y0, arm_t)
        with BuildPart() as bot_hook_bp:
            with BuildSketch(Plane.YZ.offset(sx)):
                with BuildLine():
                    Polyline(
                        (hook_y0, z_bot_out + 0.1),
                        (hook_y0 + 1.0, z_bot_out - hook_h),
                        (hook_y1, z_bot_out - hook_h),
                        (hook_y1, z_bot_out + 0.1),
                        close=True,
                    )
                make_face()
            extrude(amount=arm_w/2, both=True)

        rear = rear + top_arm + top_hook_bp.part + bot_arm + bot_hook_bp.part

    # Subtle bottom-center thumbnail pry notch at rear seam (Y = 32.0..33.6, Z = CAB_Z0)
    pry_notch = Pos(0.0, TV_FRONT_D + 0.7, CAB_Z0 + 0.6) * Box(11.0, 1.8, 1.6)
    rear = rear - pry_notch

    # Rear Horizontal Retro CRT Cooling / Speaker Acoustic Vent Slots
    for i in range(6):
        vz = 26.0 + i * 4.8
        vslot = Pos(10.0, TV_FRONT_D + TV_REAR_D - 1.5, vz) * Box(24.0, 5.4, 1.8)
        rear = rear - vslot

    # Internal Battery Retention Cradle Ribs (left rear inner face: 28mm clear bay between ribs!)
    for rx in (-29.8, -3.2):
        rib = Pos(rx, TV_FRONT_D + TV_REAR_D - WALL - 2.2, CAB_CZ) * Box(2.0, 4.6, 26.0)
        rear = rear + rib

    return rear


# =============================================================================
# 5. PARTS 3 & 4: VINTAGE KNURLED RETRO TV KNOBS
# =============================================================================
def build_retro_knob(cx, cz):
    # V2.1: beefier Ø4.8x2.8mm press-fit/glue pin (Y: -1.1 .. +1.7 inside +2.0 socket) + full Ø12.6mm flat base!
    pin = Pos(cx, 0.3, cz) * Rot(90, 0, 0) * Cylinder(radius=2.4, height=2.8)
    base = Pos(cx, -2.2, cz) * Rot(90, 0, 0) * Cylinder(radius=KNOB_D/2, height=2.2)
    drum = Pos(cx, -5.4, cz) * Rot(90, 0, 0) * Cylinder(radius=KNOB_D/2 - 0.8, height=4.2)
    knob = pin + base + drum
    bar = Pos(cx, -8.0, cz) * Box(KNOB_D - 2.2, 2.0, 2.4)
    knob = knob + bar
    for k in range(12):
        ang = k * (2.0 * math.pi / 12.0)
        fx = cx + (KNOB_D/2 - 0.6) * math.cos(ang)
        fz = cz + (KNOB_D/2 - 0.6) * math.sin(ang)
        flute = Pos(fx, -5.4, fz) * Rot(90, 0, 0) * Cylinder(radius=0.55, height=3.8)
        knob = knob - flute
    return knob


# =============================================================================
# 6. PARTS 5, 6, 7: CAPTIVE GUIDED BUTTON PLUNGERS (V2: aligned to SWITCH_AXIS_Y=11.0!)
# =============================================================================
def build_top_button(bx):
    sleeve_z0 = TOP_SW_TIP_Z + 2.2  # 63.21 mm
    foot_z0 = TOP_SW_TIP_Z + 0.15   # 61.16 mm
    cap_z0 = CAB_Z1 + 0.3           # 69.30 mm
    cap_h = 2.6

    shaft = Pos(bx, SWITCH_AXIS_Y, (foot_z0 + cap_z0 + 0.5)/2) * Cylinder(radius=TOP_BTN_SHAFT_D/2, height=(cap_z0 + 0.5) - foot_z0)
    flange = Pos(bx, SWITCH_AXIS_Y, sleeve_z0 - 0.8) * Cylinder(radius=3.5, height=1.6)
    with BuildPart() as cap_bp:
        with BuildSketch(Plane.XY.offset(cap_z0)):
            with Locations((bx, SWITCH_AXIS_Y)):
                RectangleRounded(TOP_BTN_CAP_W, TOP_BTN_CAP_D, 1.8)
        extrude(amount=cap_h)
    return shaft + flange + cap_bp.part


def build_side_button():
    foot_x0 = SIDE_SW_TIP_X + 0.15  # 26.08 mm
    r_sleeve_x0 = 32.0
    cap_x0 = TV_W/2 + 0.35          # 44.35 mm
    cap_t = 2.6

    shaft = Pos((foot_x0 + cap_x0 + 0.4)/2, SWITCH_AXIS_Y, SIDE_SW_Z) * Rot(0, 90, 0) * Cylinder(radius=SIDE_BTN_SHAFT_D/2, height=(cap_x0 + 0.4) - foot_x0)
    flange = Pos(r_sleeve_x0 - 0.8, SWITCH_AXIS_Y, SIDE_SW_Z) * Rot(0, 90, 0) * Cylinder(radius=3.5, height=1.6)
    cap = Pos(cap_x0 + cap_t/2, SWITCH_AXIS_Y, SIDE_SW_Z) * Rot(0, 90, 0) * Cylinder(radius=SIDE_BTN_CAP_D/2, height=cap_t)
    return shaft + flange + cap


# =============================================================================
# 7. PARTS 8 & 9: DETACHABLE RABBIT-EAR ANTENNAS (100% Watertight Capsule Bead!)
# =============================================================================
def build_antenna(ax, tilt_deg):
    # V2.1: wide Ø10.4mm flat bonding base (+134% area!) + beefy Ø4.6x3.6mm socket pin
    plug = Pos(ax, ANT_Y, CAB_Z1 - 1.55) * Cylinder(radius=2.3, height=4.1)  # Z: CAB_Z1-3.6 .. CAB_Z1+0.5
    base_flange = Pos(ax, ANT_Y, CAB_Z1 + 1.0) * Cylinder(radius=5.2, height=2.0)  # Large flat glue seat!
    base_dome = Pos(ax, ANT_Y, CAB_Z1 + 2.5) * Cylinder(radius=3.5, height=1.8)
    rod_len = 33.0
    with BuildPart() as bead_bp:
        Cylinder(radius=2.8, height=5.2)
        fillet(bead_bp.edges(), radius=1.8)
    rod_and_ball = (
        Pos(ax, ANT_Y, CAB_Z1 + 2.4)
        * Rot(0, tilt_deg, 0)
        * (
            (Pos(0, 0, (rod_len + 0.8) / 2.0) * Cylinder(radius=1.45, height=rod_len + 0.8))
            + (Pos(0, 0, rod_len + 0.4) * bead_bp.part)
        )
    )
    return plug + base_flange + base_dome + rod_and_ball


# =============================================================================
# 8. PARTS 10..13: MID-CENTURY SPLAYED RETRO TV LEGS (V2.1: wide Ø11.6mm glue flange!)
# =============================================================================
def build_retro_leg(lx, ly):
    sx = 1.0 if lx > 0 else -1.0
    sy = 1.0 if ly > 17.0 else -1.0
    splay_x = sx * 2.2
    splay_y = sy * 1.2
    # V2.1: beefy Ø5.6x3.2mm tenon + wide Ø11.6mm flat mounting shoulder (+59% bonding area!)
    tenon = Pos(lx, ly, CAB_Z0 + 1.6) * Cylinder(radius=2.8, height=3.2)
    collar = Pos(lx, ly, CAB_Z0 - 1.1) * Cylinder(radius=5.8, height=2.2)
    with BuildPart() as leg_bp:
        with BuildSketch(Plane.XY.offset(0.0)):
            with Locations((lx + splay_x, ly + splay_y)):
                Circle(radius=3.4)
        with BuildSketch(Plane.XY.offset(CAB_Z0 - 2.2)):
            with Locations((lx, ly)):
                Circle(radius=5.8)
        loft()
    return tenon + collar + leg_bp.part


# =============================================================================
# 9. ELECTRONICS FIT-CHECK MOCKUP & EXACT CLEARANCE AUDIT
# =============================================================================
def build_electronics_mockup():
    pcb = Pos(PCB_OX + PCB_W/2, PCB_FRONT_Y + PCB_T/2, PCB_OZ + PCB_H/2) * Box(PCB_W, PCB_T, PCB_H)
    for hx, hz in PCB_HOLES:
        pcb = pcb - (Pos(hx, PCB_FRONT_Y + PCB_T/2, hz) * Rot(90, 0, 0) * Cylinder(radius=1.05, height=3.0))
    pcb.label = "ref_pcb_40x40"
    pcb.color = Color(0.10, 0.36, 0.20)

    lcd = Pos(LCD_MOD_CX, LCD_FRONT_Y + LCD_T/2, LCD_MOD_CZ) * Box(LCD_MOD_W, LCD_T, LCD_MOD_H)
    lcd.label = "ref_lcd_2inch"
    lcd.color = Color(0.12, 0.14, 0.18)

    sw1 = Pos(VOL_UP_X, SWITCH_AXIS_Y, PCB_OZ + 39.0) * Box(4.5, 3.6, 4.0)
    sw2 = Pos(VOL_DN_X, SWITCH_AXIS_Y, PCB_OZ + 39.0) * Box(4.5, 3.6, 4.0)
    sw3 = Pos(PCB_OX + 38.9, SWITCH_AXIS_Y, SIDE_SW_Z) * Box(4.0, 3.6, 4.5)
    usbc = Pos(USBC_X, USBC_AXIS_Y, PCB_OZ + 1.8) * Box(8.94, 3.2, 6.3)
    elec_sm = Compound(children=[sw1, sw2, sw3, usbc])
    elec_sm.label = "ref_switches_usbc"
    elec_sm.color = Color(0.75, 0.76, 0.78)

    cam_b = Pos(CAM_X, 4.4, CAM_Z) * Box(8.0, 3.2, 8.0)
    cam_l = Pos(CAM_X, 1.55, CAM_Z) * Rot(90, 0, 0) * Cylinder(radius=3.35, height=2.5)
    cam = cam_b + cam_l
    cam.label = "ref_camera_gc0308"
    cam.color = Color(0.18, 0.18, 0.22)

    mic = Pos(MIC_X, 3.0, MIC_Z) * Rot(90, 0, 0) * Cylinder(radius=2.25, height=1.6)
    mic.label = "ref_mic_4015"
    mic.color = Color(0.22, 0.22, 0.25)

    bat = Pos(-17.0, 34.0, CAB_CZ) * Box(24.0, 8.5, 36.0)
    bat.label = "ref_lipo_battery"
    bat.color = Color(0.92, 0.68, 0.12)

    spk = Pos(14.0, 33.5, CAB_CZ) * Box(18.0, 7.5, 28.0)
    spk.label = "ref_cavity_speaker"
    spk.color = Color(0.16, 0.16, 0.18)

    return [pcb, lcd, elec_sm, cam, mic, bat, spk]


def export_bed_oriented_stls(parts_dict, out_dir):
    """Rotate every part flat onto its optimal zero-support FDM build-plate face (Z_min = 0)."""
    os.makedirs(out_dir, exist_ok=True)
    orientations = {
        "01_tv_cabinet_body": (90, 0, 0),      # Front rim Y=0 flat on bed (zero rear bosses!)
        "02_crt_front_bezel": (90, 0, 0),      # Front faceplate Y=-1.6 flat on bed
        "03_crt_rear_cover":  (-90, 0, 0),     # Flat back wall Y=46 down on bed
        "04_knob_upper":      (90, 0, 0),      # Dial face down, pin up
        "05_knob_lower":      (90, 0, 0),
        "06_btn_vol_up":      (180, 0, 0),     # Keycap flat top down, shaft up
        "07_btn_vol_down":    (180, 0, 0),
        "08_btn_side_power":  (0, -90, 0),     # Button cap outer face down, shaft up
        "09_antenna_left":    (90, 0, 0),      # Flat on side for max strength
        "10_antenna_right":   (90, 0, 0),
        "11_leg_fl":          (0, 0, 0),       # Foot pad flat on bed
        "12_leg_fr":          (0, 0, 0),
        "13_leg_rl":          (0, 0, 0),
        "14_leg_rr":          (0, 0, 0),
    }
    for name, solid in parts_dict.items():
        rx, ry, rz = orientations.get(name, (0, 0, 0))
        oriented = Rot(rx, ry, rz) * solid
        bb = oriented.bounding_box()
        cx = 0.5 * (bb.min.X + bb.max.X)
        cy = 0.5 * (bb.min.Y + bb.max.Y)
        grounded = Pos(-cx, -cy, -bb.min.Z) * oriented
        stl_path = os.path.join(out_dir, f"{name}.stl")
        export_stl(grounded, stl_path, tolerance=0.01, angular_tolerance=0.1)


# =============================================================================
# 10. ASSEMBLE COMPLETE MULTI-PART RETRO CRT TV (V2)
# =============================================================================
def build_assembly(include_electronics=INCLUDE_ELECTRONICS_MOCKUP):
    cream = Color(0.94, 0.90, 0.82)
    charcoal = Color(0.24, 0.23, 0.24)
    mango = Color(0.92, 0.56, 0.18)
    walnut = Color(0.45, 0.29, 0.17)
    chrome = Color(0.76, 0.78, 0.80)

    parts_dict = {}

    cabinet = build_cabinet_body()
    cabinet.label = "01_tv_cabinet_body"; cabinet.color = cream
    parts_dict[cabinet.label] = cabinet

    bezel = build_front_bezel()
    bezel.label = "02_crt_front_bezel"; bezel.color = charcoal
    parts_dict[bezel.label] = bezel

    rear = build_rear_cover()
    rear.label = "03_crt_rear_cover"; rear.color = cream
    parts_dict[rear.label] = rear

    knob_top = build_retro_knob(CTRL_CX, KNOB_Z_TOP)
    knob_top.label = "04_knob_upper"; knob_top.color = mango
    parts_dict[knob_top.label] = knob_top

    knob_mid = build_retro_knob(CTRL_CX, KNOB_Z_MID)
    knob_mid.label = "05_knob_lower"; knob_mid.color = mango
    parts_dict[knob_mid.label] = knob_mid

    btn_vol_up = build_top_button(VOL_UP_X)
    btn_vol_up.label = "06_btn_vol_up"; btn_vol_up.color = mango
    parts_dict[btn_vol_up.label] = btn_vol_up

    btn_vol_dn = build_top_button(VOL_DN_X)
    btn_vol_dn.label = "07_btn_vol_down"; btn_vol_dn.color = mango
    parts_dict[btn_vol_dn.label] = btn_vol_dn

    btn_power = build_side_button()
    btn_power.label = "08_btn_side_power"; btn_power.color = mango
    parts_dict[btn_power.label] = btn_power

    ant_l = build_antenna(ANT_LEFT_X, -26.0)
    ant_l.label = "09_antenna_left"; ant_l.color = chrome
    parts_dict[ant_l.label] = ant_l

    ant_r = build_antenna(ANT_RIGHT_X, 26.0)
    ant_r.label = "10_antenna_right"; ant_r.color = chrome
    parts_dict[ant_r.label] = ant_r

    for name, (lx, ly) in zip(["11_leg_fl", "12_leg_fr", "13_leg_rl", "14_leg_rr"], LEG_POS):
        lg = build_retro_leg(lx, ly)
        lg.label = name; lg.color = walnut
        parts_dict[lg.label] = lg

    enclosure_parts = list(parts_dict.values())

    if RUN_ELECTRONICS_FIT_AUDIT:
        elec_parts = build_electronics_mockup()
        clashes = []
        for ep in elec_parts:
            for hp in enclosure_parts:
                inter = ep & hp
                vol = inter.volume if inter and hasattr(inter, "volume") else 0.0
                if vol > 0.05:
                    clashes.append((ep.label, hp.label, round(vol, 3)))
        print(f"ELECTRONICS_FIT_AUDIT: checked {len(elec_parts)}x{len(enclosure_parts)} pairs, clashes={clashes}")

    if EXPORT_BED_ORIENTED_STLS:
        export_bed_oriented_stls(parts_dict, BED_STL_DIR)
        print(f"BED_ORIENTED_STLS exported ({len(parts_dict)} parts) -> {BED_STL_DIR}")

    all_parts = list(enclosure_parts)
    if include_electronics:
        all_parts.extend(build_electronics_mockup())

    return Compound(label="Mango_Retro_CRT_TV_V2", children=all_parts)


result = build_assembly()

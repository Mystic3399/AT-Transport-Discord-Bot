"""Premium A&T provider fronts using the approved dynamic-field artwork."""
from pathlib import Path
from io import BytesIO
from decimal import Decimal, ROUND_CEILING
from datetime import datetime, timezone
from collections.abc import Mapping
from zipfile import ZipFile
from PIL import Image, ImageDraw, ImageFont, ImageOps
import tachograph

ROOT = Path(__file__).resolve().parent
ART = ROOT / 'assets/tachograph/provider-premium'
FONT = ROOT / 'assets/profile/fonts/LiberationSans-Bold.ttf'
PALETTE = {
    'trucksbook': '#80DCFF',
    'trucky': '#FFBE74',
    'haulmp': '#65F5C2',
    'combined': '#8ADFFF',
}
STATUS = {
    'Verified': ('VERIFIED', '#70F1B7'),
    'Connected': ('CONNECTED', '#8ADFFF'),
    'Linked — verification pending': ('LINKED / PENDING', '#FFE09A'),
    'Selected — review pending': ('A&T MEMBER CONFIRMED', '#FFE09A'),
    'Pending verification': ('PENDING', '#FFE09A'),
    'Not linked': ('NOT LINKED', '#C3CED7'),
    'Status unavailable': ('UNAVAILABLE', '#C3CED7'),
}


def _font(size):
    return ImageFont.truetype(str(FONT), size)


def fit(draw, box, value, *, size=43, min_size=15, fill='#F0F7FF', align='center'):
    """One bounded line; shrink or ellipsize before painting."""
    left, top, right, bottom = box
    value = str(value)
    size = min(size, bottom - top - 5)
    while size > min_size and draw.textlength(value, font=_font(size)) > right - left - 6:
        size -= 1
    font = _font(max(min_size, size))
    if draw.textlength(value, font=font) > right - left - 6:
        while len(value) > 1 and draw.textlength(value + '…', font=font) > right - left - 6:
            value = value[:-1]
        value += '…'
    bbox = draw.textbbox((0, 0), value, font=font, stroke_width=1)
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = left + 3 if align == 'left' else left + (right - left - w) / 2
    y = top + (bottom - top - h) / 2 - bbox[1]
    draw.text((x, y), value, font=font, fill=fill, stroke_width=1, stroke_fill='#020C13')
    return bbox


def flag(img, box, code):
    if not code:
        return
    country = tachograph.countries().get(code)
    if not country:
        return
    try:
        with ZipFile(tachograph.FLAGS) as z, Image.open(BytesIO(z.read(country['flag']))) as f:
            x, y, r, b = box
            im = ImageOps.contain(f.convert('RGBA'), (r-x, b-y))
            img.paste(im, (x+(r-x-im.width)//2, y+(b-y-im.height)//2), im)
    except (KeyError, OSError, ValueError):
        return


def _status(draw, box, status):
    label, colour = STATUS.get(status, ('UNAVAILABLE', '#C3CED7'))
    if status=='Selected — review pending' and box[2]-box[0]<220:
        label='MEMBER CONFIRMED'
    # Exact verified status only gets a geometric checkmark. Liberation Sans
    # lacks a glyph for it; drawing the mark avoids a tofu box.
    if status == 'Verified':
        x, y, r, b = box
        center = (y+b)//2
        draw.line((x+9, center, x+15, center+6, x+26, center-7), fill=colour, width=3, joint='curve')
        box = (x+30, y, r, b)
    fit(draw, box, label, size=27, fill=colour)


def _value(value):
    return f'{int(Decimal(str(value))):,}' if value is not None else 'UNAVAILABLE'


def _number_box(draw, box, value, accent, size=53):
    fit(draw, box, _value(value), size=size, fill=accent if value is not None else '#C8D1DC')


def _public_haulmp(record):
    """A displayed-only public total, never eligible job or ownership evidence."""
    report = record.get('haulmp_public_report')
    if not isinstance(report, Mapping) or report.get('status') not in ('fresh', 'stale'):
        return None
    miles = report.get('miles')
    if not isinstance(miles, Decimal) or not miles.is_finite() or miles < 0:
        return None
    checked = report.get('checked_at')
    checked = checked.astimezone(timezone.utc).strftime('%d %b %Y %H:%M UTC') if isinstance(checked, datetime) and checked.tzinfo and checked.utcoffset() is not None else 'CHECK TIME UNKNOWN'
    return miles, report['status'] == 'stale', checked


def _identity(img, d, name, record, box, rolebox, flagbox=None):
    # Display number comes from the persistent allocator, never a spoofable
    # nickname prefix. Strip the prefix only for display-name formatting.
    _, display = tachograph.driver_identity(name)
    number = record.get('driver_number')
    label = (f'{number:03d} | ' if type(number) is int and 1 <= number <= 999 else '') + display
    fit(d, box, label, size=40, min_size=23, align='left')
    role = record.get('role')
    if role:
        fit(d, rolebox, role, size=30, min_size=22, fill='#C7DFF0', align='left')
    if flagbox:
        flag(img, flagbox, record.get('country_code'))


# Original concept art contains illustrative identities, flags, figures,
# status ticks and progress. Mask every dynamic region on every render,
# including default/unavailable states. Layout rectangles deliberately include
# the antialiasing and shadow of original lettering.
MASKS = {
    'trucksbook': (
        (605,253,1125,299), (605,300,1156,367),
        (1009,437,1295,543), (1001,602,1280,714),
        (174,812,421,876), (1140,804,1515,858),
        (374,910,1222,956),
    ),
    'trucky': (
        (267,274,390,368), (436,260,1010,304), (424,310,979,369),
        (275,488,527,573), (765,488,982,575),
        (170,650,438,713), (588,643,941,708),
        (614,748,973,798), (290,902,1315,957),
    ),
    'haulmp': (
        (541,282,665,372), (706,267,1101,311), (707,312,1235,375),
        (806,502,1233,588), (830,619,1199,651),
        (1176,794,1516,839), (326,891,1283,944),
    ),
    'combined': (
        (510,269,614,345), (627,251,1028,356),
        (610,385,996,459), (441,597,620,670),
        (633,597,822,670), (836,597,1014,670),
        *((1341,329+63*i,1537,378+63*i) for i in range(6)),
        (529,764,756,809), (1269,764,1518,810),
        (205,818,753,843), (947,819,1508,843),
        (423,901,1202,950),
    ),
}


def _mask_original(img, source):
    """Deterministic dark instrument panels within the approved artwork."""
    d = ImageDraw.Draw(img)
    top, bottom = ('#102D48', '#041725') if source in ('combined','trucksbook') else (
        ('#1E2026','#080D16') if source=='trucky' else ('#07342E','#041C1A')
    )
    from PIL import ImageColor
    lo, hi = ImageColor.getrgb(top), ImageColor.getrgb(bottom)
    # Rectangular masks retain complete coverage of lettering and antialiasing;
    # a gentle gradient reads as a purposeful data inset, not a blank block.
    for x,y,r,b in MASKS[source]:
        for row in range(y,b+1):
            t = (row-y)/max(1,b-y)
            colour=tuple(round(a+(z-a)*t) for a,z in zip(lo,hi))
            d.line((x,row,r,row),fill=colour)
    return img


def _open(source):
    with Image.open(ART / (source+'.png')) as asset:
        img=asset.convert('RGB')
    if img.size!=(1584,993):
        raise ValueError('Premium Tacho art has unexpected dimensions')
    return _mask_original(img,source)


def _out(img):
    output = BytesIO()
    img.save(output, 'PNG', compress_level=6)
    output.seek(0)
    return output


def render_source(name, source, record):
    img = _open(source)
    d = ImageDraw.Draw(img)
    accent = PALETTE[source]
    data = record.get('mileage') if record.get('status') == 'Verified' else None
    if source == 'trucksbook':
        _identity(img, d, name, record, (610,263,1120,299), (610,313,1075,365))
        if record.get('country_code'):
            flag(img, (1080,312,1155,365), record['country_code'])
        _number_box(d, (1005,448,1290,539), data.get('real') if data else None, accent)
        # TrucksBook Race is deliberately not part of the existing accepted
        # mileage source. Do not show invented or misleading zero Race miles.
        fit(d, (1000,612,1270,705), 'NOT TRACKED', size=37, fill='#C8D1DC')
        _number_box(d, (176,814,414,874), data.get('jobs') if data else None, accent, 48)
        d.rounded_rectangle((1143,807,1515,853), radius=16, fill='#052338', outline='#57B9EB')
        _status(d, (1153,810,1505,849), record.get('status'))
        fit(d, (388,911,1207,955), 'DRIVEN BEYOND HORIZONS', size=42,fill='#E7F6FF')
    elif source == 'trucky':
        _identity(img, d, name, record, (436,262,1005,304), (428,312,970,367), (275,283,382,362))
        _number_box(d, (274,485,527,572), data.get('real') if data else None, '#7BE6FF')
        _number_box(d, (765,485,982,571), data.get('race') if data else None, accent)
        _number_box(d, (164,650,433,711), data.get('jobs') if data else None, accent, 48)
        fit(d, (588,659,944,707), 'RETAINED RECORDS ONLY' if data else 'NOT AVAILABLE', size=24, fill='#B9DCEE')
        d.rounded_rectangle((615,749,972,798), radius=10, fill='#121D2A', outline='#F6AA45')
        _status(d, (625,752,961,796), record.get('status'))
        fit(d, (304,904,1301,955), 'DRIVEN BEYOND HORIZONS', size=49,fill='#FFF2DE')
    elif source == 'haulmp':
        _identity(img, d, name, record, (708,271,1100,326), (707,326,1220,374), (549,290,657,366))
        # Never infer company/Combined HaulMP miles from public roster totals.
        driven = record.get('haulmp_miles_driven') if record.get('status') == 'Verified' else None
        public = _public_haulmp(record)
        if public:
            miles, stale, checked = public
            _number_box(d, (806,500,1233,587), miles, '#FFE09A' if stale else accent, 67)
            fit(d, (829,620,1196,650), 'PUBLIC REPORTED TOTAL' + (' • STALE' if stale else ''), size=23, fill='#FFE09A')
        else:
            _number_box(d, (806,500,1233,587), driven, accent, 67)
            caption = ('SOURCE MILEAGE ONLY' if driven is not None else 'PUBLIC REPORT UNAVAILABLE' if record.get('haulmp_public_reporting_active')
                       else 'TRACKING NOT CONNECTED' if record.get('status') == 'Selected — review pending' else 'TRACKING UNAVAILABLE')
            fit(d, (829,620,1196,650), caption, size=23, fill=accent)
        d.rounded_rectangle((1178,795,1512,837), radius=10, fill='#052723')
        _status(d, (1182,796,1508,835), 'Selected — review pending' if public else record.get('status'))
        if public:
            fit(d,(336,895,1270,919),'NOT CREDITED • OWNERSHIP UNVERIFIED • MILEAGE SCOPE UNKNOWN',size=23,fill='#FFE09A')
            fit(d,(336,920,1270,941),('STALE • LAST CHECKED ' if stale else 'LAST CHECKED ')+checked,size=20,fill='#D8FAEF')
        elif record.get('haulmp_public_reporting_active'):
            fit(d,(336,895,1270,919),'PUBLIC REPORT NOT AVAILABLE • TRY A FRESH CARD LATER',size=23,fill='#FFE09A')
            fit(d,(336,920,1270,941),'VERIFIED MILEAGE CREDIT PENDING SECURE LINK',size=20,fill='#D8FAEF')
        else:
            fit(d,(336,895,714,941),'A&T SOURCE CARD',size=29,fill='#D8FAEF')
            fit(d,(725,895,1270,941),'DRIVEN BEYOND HORIZONS',size=34,fill='#E7FDF6')
    else:
        raise ValueError('Unknown provider card source')
    return _out(img)


def _bar(d, box, rank, accent):
    x, y, r, b = box
    if rank is None:
        fit(d, box, 'RANK UNAVAILABLE', size=24)
        return
    target = rank['target']
    start = Decimal(rank.get('current_miles', rank['current']))
    fraction = Decimal(1) if target is None else min(max((rank['miles']-start)/(Decimal(target)-start), Decimal(0)), Decimal(1))
    width = int((r-x-8)*fraction)
    if width:
        d.rounded_rectangle((x+4,y+4,x+4+width,b-4), radius=8, fill=accent)
    remaining = int(rank['remaining'].to_integral_value(rounding=ROUND_CEILING))
    caption = (f'{rank["name"]} • {remaining:,} mi to {rank["next_name"]}' if target else f'{rank["name"]} • Maximum rank')
    fit(d, box, caption, size=22, fill='#FFFFFF')


def render_master(name, record):
    img = _open('combined')
    d = ImageDraw.Draw(img)
    _identity(img, d, name, record, (630,257,1020,313), (630,311,1020,360), (518,277,606,341))
    label = record['real_rank']['name'] if record.get('real_rank') else 'COMBINED PROGRESSION'
    fit(d, (615,384,985,461), label, size=36)
    _number_box(d, (446,596,617,668), record['real'], '#7ADDFF', 48)
    _number_box(d, (637,596,820,668), record['race'], '#FFD58A', 48)
    public = _public_haulmp(record)
    if public:
        miles, stale, checked = public
        _number_box(d, (839,597,1009,635), miles, '#FFE09A' if stale else '#83F3B6', 35)
        fit(d, (839,636,1009,652), 'PUBLIC / NOT CREDITED', size=14, min_size=10, fill='#FFE09A')
        fit(d, (839,652,1009,668), 'STALE' if stale else 'SCOPE UNKNOWN', size=14, min_size=10, fill='#FFE09A')
    elif record['connections'].get('HaulMP')=='Selected — review pending':
        if record.get('haulmp_public_reporting_active'):
            fit(d, (839,598,1009,632), 'PUBLIC REPORT', size=20, fill='#83F3B6')
            fit(d, (839,632,1009,668), 'UNAVAILABLE', size=20, fill='#83F3B6')
        else:
            fit(d, (839,596,1009,668), 'NOT CONNECTED', size=24, fill='#83F3B6')
    else:
        _number_box(d, (839,596,1009,668), None, '#83F3B6', 40)
    for i, label in enumerate(('Steam','Discord','TrucksBook','Trucky','HaulMP','Drivers Hub')):
        y = 329+i*63
        _status(d, (1341,y,1535,y+48), 'Selected — review pending' if label=='HaulMP' and public else record['connections'].get(label, 'Status unavailable'))
    _bar(d, (203,816,755,845), record.get('real_rank'), '#287BA4')
    _bar(d, (944,816,1511,846), record.get('race_rank'), '#A25D24')
    fit(d, (428,906,690,946), 'MODS: 40K REAL OR 60K RACE', size=22, fill='#E9F6FF')
    fit(d, (700,906,1194,946), 'DRIVEN BEYOND HORIZONS', size=31,fill='#E7F6FF')
    return _out(img)

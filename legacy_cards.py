"""A&T Legacy Collection: dynamic front and reverse artwork.

Clean static illustrations contain no driver records, sample figures or badges.
The credited ledger, provider evidence, account status, rank artwork and preference
keys remain the sole authority for every data field painted here.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import unicodedata

from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageColor
import tachograph
import trailer_catalog
from provider_premium_art import _public_haulmp, flag, STATUS
from shared_driver_ranks import race_threshold

ART = tachograph.ART / "legacy"
FONT = Path(__file__).parent / "assets/profile/fonts"
W, H = 1584, 993
SILVER = "#f5edde"
GOLD = "#ffd68d"
BLUE = "#8ee7ff"
GREEN = "#6ff4c2"
MUTED = "#c2cbd4"
DARK = "#081421"
ACCENT = {"combined": BLUE, "trucksbook": BLUE, "trucky": "#ffb86c", "haulmp": GREEN}

@lru_cache(maxsize=512)
def _font(size, italic=False, sans=False, numbers=False):
    if sans:
        name = "LiberationSans-Bold.ttf"
    elif numbers:
        name = "BodoniModa_700Bold_Italic.ttf" if italic else "BodoniModa_700Bold.ttf"
    else:
        name = "CormorantGaramond_700Bold_Italic.ttf" if italic else "CormorantGaramond_700Bold.ttf"
    return ImageFont.truetype(str(FONT / name), size)

def _text(img, box, value, size=36, colour=SILVER, italic=False, align="center",
          metal=False, min_size=12, sans=False, dark_ink=False, numbers=False):
    """Fit every dynamic value inside an inset; never paint outside the box."""
    x, y, r, b = map(int, box)
    value = " ".join(str("" if value is None else value).split())
    if not value or r <= x + 6 or b <= y + 6:
        return
    d = ImageDraw.Draw(img)
    size = max(7, min(int(size), int((b-y)*1.47)))
    def bounds(s):
        f = _font(s, italic, sans, numbers)
        z = d.textbbox((0,0),value,font=f,stroke_width=0)
        return f,z
    while size > 7:
        f,bb = bounds(size)
        if bb[2]-bb[0] <= r-x-8 and bb[3]-bb[1] <= b-y-5:break
        if size <= min_size and bb[3]-bb[1] <= b-y-5:break
        size -= 1
    f,bb = bounds(size)
    while len(value)>1 and (bb[2]-bb[0]>r-x-8 or bb[3]-bb[1]>b-y-5):
        value=value[:-2].rstrip()+"…"
        if value=="…":break
        bb=d.textbbox((0,0),value,font=f)
    tw,th=bb[2]-bb[0],bb[3]-bb[1]
    if tw>r-x-4 or th>b-y-3:return
    lx=x+4 if align=="left" else r-tw-4 if align=="right" else (x+r-tw)//2
    ty=y+(b-y-th)//2
    pos=(lx-bb[0],ty-bb[1])
    if dark_ink:
        d.text((pos[0]+1,pos[1]+1),value,font=f,fill="#d2c9ae")
        d.text(pos,value,font=f,fill="#20242b")
        return
    d.text((pos[0]+2,pos[1]+2),value,font=f,fill="#03090e",stroke_width=2,stroke_fill="#03090e")
    if not metal:
        d.text(pos,value,font=f,fill=colour)
        return
    mask=Image.new("L",(tw+4,th+4),0);md=ImageDraw.Draw(mask)
    md.text((2-bb[0],2-bb[1]),value,font=f,fill=255)
    hi=ImageColor.getrgb(colour); grad=Image.new("RGB",mask.size);gd=ImageDraw.Draw(grad)
    for i in range(mask.height):
        t=i/max(1,mask.height-1)
        factor=(1.12-.34*t) if t<.5 else .78+.28*(t-.5)*2
        gd.line((0,i,mask.width,i),fill=tuple(min(255,round(c*factor)) for c in hi))
    img.paste(grad,(lx-2,ty-2),mask)

def _num(value, places=0):
    if value is None:return "UNAVAILABLE"
    try:
        n=Decimal(str(value))
        if n.is_finite() and n>=0:
            return f"{n:,.{places}f}" if places else f"{int(n):,}"
    except (InvalidOperation,ValueError,TypeError,ArithmeticError):pass
    return "UNAVAILABLE"

def _safe_rank(value,race=False):
    if _num(value)=="UNAVAILABLE":return None
    return tachograph.progression(value,race=race)

@lru_cache(maxsize=8)
def _background(source, side):
    if source not in ACCENT or side not in ("front","back"):
        raise ValueError("Unknown Legacy card")
    with Image.open(ART / f"{source}-{side}.webp") as f:
        return f.convert("RGB").resize((W,H),Image.Resampling.LANCZOS)

def _base(source, side):return _background(source,side).copy()

def _paste(img, asset, box):
    x,y,r,b=map(int,box)
    a=ImageOps.contain(asset.convert("RGBA"),(r-x,b-y),Image.Resampling.LANCZOS)
    img.paste(a,(x+(r-x-a.width)//2,y+(b-y-a.height)//2),a)

def _vehicle(img, record, box):
    """Paint the complete selected fleet scene, including its original road.

    Vehicles, trailers, recovery loads and road shadows are one coherent
    illustration. Never place a detached truck layer on another road.
    """
    key=record.get("truck_key")
    trucks=tachograph.available_trucks()
    trailer=record.get("trailer_key")
    if not isinstance(key,str) or key not in trucks:
        key="scania-s-r-next-gen"
        trailer="auto"
        name="A&T FLEET ARTWORK"
    else:name=trucks[key]
    x,y,r,b=box
    # Master has an extra-wide reveal so the whole articulated rig is visible.
    if box==(805,181,1507,654):
        x,y,r,b=654,191,1538,696
    w,h=r-x,b-y
    # Full-scene aspect crop trims sky/road rather than any vehicle width.
    # The smallest career panel is letterboxed to show the complete artwork.
    with Image.open(trailer_catalog.scene_path(key,trailer)) as f:
        photo=ImageOps.fit(f.convert("RGB"),(w-18,h-18),Image.Resampling.LANCZOS,centering=(.5,.53)) if w/h<2 else ImageOps.pad(f.convert("RGB"),(w-12,h-12),method=Image.Resampling.LANCZOS,color="#071421")
    d=ImageDraw.Draw(img)
    d.rounded_rectangle((x,y,r,b),18 if h>=350 else 9,fill="#081421",outline="#aebdc9",width=3)
    trim="#e0a665" if box==(860,183,1517,621) else "#80c4aa" if box==(65,240,960,770) else "#cbb990"
    d.rounded_rectangle((x+4,y+4,r-4,b-4),16 if h>=350 else 7,outline=trim,width=2)
    mask=Image.new("L",photo.size,0)
    ImageDraw.Draw(mask).rounded_rectangle((0,0,photo.width-1,photo.height-1),12 if h>=350 else 5,fill=255)
    img.paste(photo,(x+(w-photo.width)//2,y+(h-photo.height)//2),mask)
    return name.upper()


def _vehicle_caption(record,name):
    key=record.get("truck_key")
    if not isinstance(key,str) or key not in tachograph.available_trucks():
        return trailer_catalog.caption("scania-s-r-next-gen","auto",name)
    return trailer_catalog.caption(key,record.get("trailer_key"),name)


def _driver(name,record):
    _,display=tachograph.driver_identity(name)
    n=record.get("driver_number")
    num=f"DRIVER {n:03d}" if type(n) is int and 1<=n<=999 else "A&T DRIVER"
    return num,display.upper()

def _country(img, record, box, flagbox=None, align="left"):
    code=record.get("country_code")
    name=tachograph.countries().get(code,{}).get("name")
    if name and flagbox:flag(img,flagbox,code)
    _text(img,box,name.upper() if name else "COUNTRY NOT SET",30,align=align,italic=True,min_size=14)

def _status(status):
    if status=="Selected — review pending":return "MEMBER CONFIRMED",GOLD
    if status=="Linked — verification pending":return "LINKED / PENDING",GOLD
    if status=="A&T tracking linked":return "TRACKING LINKED",BLUE
    if status=="Verified":return "VERIFIED",GREEN
    return STATUS.get(status,("UNAVAILABLE",MUTED))

def _account_name(value):
    # Public-facing handles only: no private email, raw IDs, control or
    # direction-changing characters, or invented names for missing links.
    if not isinstance(value,str):return None
    value=" ".join("".join(c for c in value if unicodedata.category(c) not in ("Cc","Cf")).split())
    if not value or value.isdecimal() or ("@" in value and "." in value.split("@")[-1]) or "://" in value:
        return None
    if value.lower() in ("a&t driver","trucky driver","linked","not linked","unknown","none") or value.startswith("__unlinked_driver_"):
        return None
    return value[:100]

def _account_line(source,record):
    status=record.get("status")
    if status in (None,"Not linked"):return "ACCOUNT NOT LINKED"
    name=_account_name(record.get("name"))
    return f"ACCOUNT: {name}" if name else "ACCOUNT NAME NOT AVAILABLE"

def _account_panel(img,box,source,record,status,colour):
    x,y,r,b=box
    mid=y+(b-y)//2
    _text(img,(x,y,r,mid),_account_line(source,record),25,colour=SILVER,sans=True,min_size=15)
    _text(img,(x,mid,r,b),status,23,colour=colour,sans=True,min_size=13)

def connection_badge(status,name=None):
    """Uniform presentation only. Evidence status and credit gates stay intact.

    A roster-matched HaulMP handle connects the public report, never establishes
    private ownership. An unconfirmed request is still labelled pending.
    """
    if status in ("Verified","Connected","A&T tracking linked","Linked — verification pending"):
        return "CONNECTED",GREEN
    if status=="Selected — review pending":
        return ("CONNECTED",GREEN) if _account_name(name) else ("PENDING",GOLD)
    if status=="Pending verification":return "PENDING",GOLD
    if status=="Not linked":return "NOT CONNECTED",MUTED
    return "UNAVAILABLE",MUTED

def _rank_art(img,box,rank,race=False):
    if rank is not None:
        badge=tachograph.race_badge(rank["current"]) if race else tachograph.badge(rank["current"],False)
        _paste(img,badge,box)
    else:
        _text(img,box,"NOT AVAILABLE",24,colour=MUTED,sans=True,min_size=15)

def _remaining(rank):
    if rank is None:return "TOTAL UNAVAILABLE"
    if rank["target"] is None:return "MAX RANK"
    return f'{int(rank["remaining"].to_integral_value(rounding=ROUND_CEILING)):,} MI TO {rank["next_name"].upper()}'

def _bar(img,box,rank,colour):
    x,y,r,b=map(int,box);d=ImageDraw.Draw(img)
    d.rounded_rectangle(box,radius=max(2,(b-y)//2),fill="#06121f",outline="#7891a5",width=1)
    if rank is None:return
    start=Decimal(rank.get("current_miles",rank["current"]))
    target=rank["target"]
    fraction=Decimal(1) if target is None else min(max((rank["miles"]-start)/(Decimal(target)-start),Decimal(0)),Decimal(1))
    width=max(0,int((r-x-4)*fraction))
    if width:d.rounded_rectangle((x+2,y+2,x+2+width,b-2),radius=max(1,(b-y-4)//2),fill=colour)

def render_master(name,record):
    img=_base("combined","front")
    truck=_vehicle(img,record,(805,181,1507,654))
    num,display=_driver(name,record)
    _text(img,(116,196,650,237),num,39,italic=True,align="left",metal=True,numbers=True)
    _text(img,(112,244,616,318),display,74,italic=True,align="left",metal=True,min_size=21)
    _text(img,(147,331,416,365),record.get("role") or "A&T DRIVER",30,italic=True,min_size=15)
    _country(img,record,(204,372,670,416),(130,376,195,413))
    _text(img,(130,422,648,449),_vehicle_caption(record,truck),27,italic=True,align="left",min_size=14)
    for i,(rank,race,colour) in enumerate(((record.get("real_rank"),False,BLUE),(record.get("race_rank"),True,GOLD))):
        x=(142,404)[i]
        _rank_art(img,(x,452,x+199,648),rank,race)
        _text(img,(x-12,647,x+211,672),_remaining(rank),24,colour=colour,italic=True,min_size=13)
        _bar(img,(x-8,680,x+204,689),rank,colour)
    _text(img,(186,748,552,825),_num(record.get("real")),104,metal=True,italic=True,numbers=True)
    _text(img,(650,748,938,825),_num(record.get("race")),104,colour=GOLD,metal=True,italic=True,numbers=True)
    report=_public_haulmp(record)
    _text(img,(1043,748,1392,810),_num(report[0]) if report else "UNAVAILABLE",97,colour=GREEN,metal=True,italic=True,numbers=True)
    _text(img,(1035,812,1400,835),("PUBLIC / NOT CREDITED"+(" • STALE" if report[1] else "")) if report else "PUBLIC REPORT UNAVAILABLE",20,min_size=13,sans=True)
    # Six readable connection tiles: platform, exact saved name, status.
    # Replace only the existing connection strip, not the surrounding artwork.
    d=ImageDraw.Draw(img)
    d.rounded_rectangle((91,854,1494,925),radius=16,fill="#081421",outline="#8499a6",width=2)
    keys=("Steam","Discord","TrucksBook","Trucky","HaulMP","Drivers Hub")
    for i,key in enumerate(keys):
        x=96+i*232
        if i:d.line((x-3,862,x-3,918),fill="#3f5c70",width=1)
        status=record.get("connections",{}).get(key)
        label,colour=_status(status)
        name=_account_name(record.get("connection_names",{}).get(key))
        _text(img,(x,859,x+228,879),key.upper(),19,colour=BLUE,sans=True,min_size=14)
        _text(img,(x,880,x+228,903),name or ("LINKED PROFILE" if key=="Drivers Hub" and status=="Connected" else "—" if status in (None,"Not linked","Status unavailable") else "NAME UNAVAILABLE"),23,sans=True,min_size=13)
        _text(img,(x,903,x+228,922),label,17,colour=colour,sans=True,min_size=11)
    _text(img,(1210,932,1496,961),"MODS MILEAGE TARGET MET" if record.get("eligible_mileage") else "MODS: 40K COMBINED REAL OR 60K TRUCKY RACE",18,colour=GOLD,sans=True,min_size=11)
    return output(img)

def _source_data(record):
    return record.get("mileage") if record.get("status")=="Verified" or (record.get("status")=="A&T tracking linked" and record.get("scope")=="at_credited") else None

def render_source(name,source,record):
    img=_base(source,"front")
    num,display=_driver(name,record)
    role=record.get("role") or "A&T DRIVER"
    status,col=_status(record.get("status"))
    data=_source_data(record)
    if source=="trucksbook":
        truck=_vehicle(img,record,(60,238,820,704))
        _text(img,(1070,218,1530,260),num,38,metal=True,italic=True,numbers=True)
        _text(img,(990,269,1535,337),display,67,metal=True,italic=True,min_size=22)
        _text(img,(1100,350,1419,382),role,31,italic=True,dark_ink=True,min_size=14)
        _country(img,record,(1217,407,1514,452),(1135,404,1210,452))
        _text(img,(1041,461,1515,491),_vehicle_caption(record,truck),30,italic=True,min_size=15)
        _rank_art(img,(1045,557,1277,750),record.get("real_rank"))
        _rank_art(img,(1281,557,1515,750),record.get("race_rank"),True)
        _text(img,(359,767,674,845),_num(data.get("real") if data else None),104,metal=True,italic=True,numbers=True)
        _text(img,(723,767,1029,845),_num(data.get("jobs") if data else None),104,metal=True,italic=True,numbers=True)
        _account_panel(img,(145,878,597,925),source,record,status+" CONNECTION" if status=="VERIFIED" else "A&T CREDITED • LINKED" if record.get("scope")=="at_credited" else status,col)
    elif source=="trucky":
        truck=_vehicle(img,record,(860,183,1517,621))
        _text(img,(114,193,680,236),num,39,metal=True,italic=True,align="left",numbers=True)
        _text(img,(107,246,676,309),display,69,metal=True,italic=True,align="left",min_size=22)
        _text(img,(135,315,445,352),role,31,italic=True,min_size=14)
        _country(img,record,(209,362,667,407),(125,365,200,402))
        _text(img,(120,410,650,437),_vehicle_caption(record,truck),29,italic=True,align="left",min_size=15)
        _rank_art(img,(125,443,315,615),record.get("real_rank"))
        _rank_art(img,(348,443,536,615),record.get("race_rank"),True)
        _text(img,(186,711,510,784),_num(data.get("real") if data else None),104,metal=True,italic=True,numbers=True)
        _text(img,(626,711,951,784),_num(data.get("race") if data else None),104,colour=GOLD,metal=True,italic=True,numbers=True)
        _text(img,(1090,711,1486,784),_num(data.get("jobs") if data else None),104,metal=True,italic=True,numbers=True)
        _account_panel(img,(174,832,546,892),source,record,status+" CONNECTION" if status=="VERIFIED" else status,col)
    elif source=="haulmp":
        truck=_vehicle(img,record,(65,240,960,770))
        _text(img,(1250,143,1521,197),num,39,metal=True,italic=True,min_size=15,numbers=True)
        _text(img,(1171,207,1532,259),display,56,metal=True,italic=True,min_size=18)
        _text(img,(1222,270,1500,308),role,27,italic=True,min_size=14)
        _country(img,record,(1207,313,1539,366),(1110,320,1201,359))
        _text(img,(1134,378,1515,415),_vehicle_caption(record,truck),28,italic=True,min_size=13)
        report=_public_haulmp(record)
        _text(img,(1128,631,1469,728),_num(report[0]) if report else "UNAVAILABLE",104,colour=GOLD,metal=True,italic=True,min_size=20,numbers=True)
        _text(img,(1150,742,1445,788),("PUBLIC REPORTED TOTAL"+(" • STALE" if report[1] else "")) if report else "PUBLIC REPORT UNAVAILABLE",25,italic=True,min_size=14)
        _account_panel(img,(107,840,1090,891),source,record,
            "MEMBERSHIP FOUND • OWNERSHIP PENDING • NO CREDIT" if record.get("status")=="Selected — review pending" else status+" • PUBLIC MILES NOT CREDITED",col)
    else:raise ValueError("Unknown source")
    return output(img)

def _career_rank(img,rank,base,race=False):
    colour=GOLD if race else BLUE
    _rank_art(img,(240,base-7,391,base+127),rank,race)
    label=(rank["name"].upper()+" • "+("RACE" if race else "REAL")) if rank else ("RACE UNAVAILABLE" if race else "REAL UNAVAILABLE")
    _text(img,(426,base+2,743,base+28),label,29,colour=colour,italic=True,min_size=15)
    _text(img,(409,base+29,784,base+65),(_num(rank["miles"])+" MI") if rank else "UNAVAILABLE",43,italic=True,metal=True,align="left",numbers=True)
    _text(img,(409,base+69,785,base+91),_remaining(rank),23,colour=colour,italic=True,align="left",min_size=12)
    _bar(img,(411,base+102,775,base+112),rank,colour)

def render_career(name,profile,prefs,driver_number=None):
    img=_base("combined","back")
    num,display=_driver(name,{"driver_number":driver_number})
    _text(img,(300,243,749,271),num+" • "+display,31,italic=True,metal=True,min_size=14,numbers=True)
    real=_safe_rank(profile.get("real_miles")); race=_safe_rank(profile.get("trucky_race_miles"),True)
    _career_rank(img,real,319)
    _career_rank(img,race,455,True)
    stats=(("jobs_completed",False),("average_job_distance",True),("longest_job_distance",True),("weekly_wins",False))
    for (key,dist),box in zip(stats,((107,646,211,680),(288,646,413,680),(493,646,621,680),(711,646,793,680))):
        val=_num(profile.get(key))
        _text(img,box,val+(" MI" if dist and val!="UNAVAILABLE" else ""),37,colour=GOLD,italic=True,metal=True,min_size=14,numbers=True)
    monthly=profile.get("monthly_real_miles");target=profile.get("monthly_target") or 10000
    amount=_num(monthly);goal=_num(target)
    label=(amount+" / "+goal+" MI") if amount!="UNAVAILABLE" else "MONTHLY TOTAL UNAVAILABLE"
    _text(img,(249,696,568,748),label,43,italic=True,metal=True,min_size=17,numbers=True)
    reached=amount!="UNAVAILABLE" and goal!="UNAVAILABLE" and Decimal(str(monthly))>=Decimal(str(target))
    info="TARGET MET" if reached else ("TARGET UNAVAILABLE" if amount=="UNAVAILABLE" else f'{max(0,int(Decimal(str(target))-Decimal(str(monthly)))):,} MI TO TARGET')
    _text(img,(584,700,800,726),info,27,colour=GREEN if reached else BLUE,italic=True,min_size=15)
    extra=str(profile.get("monthly_label") or "")+ (f" • {profile['target_streak']} MONTH STREAK" if profile.get("target_streak") else "")
    _text(img,(580,729,801,748),extra,18,colour=MUTED,sans=True,min_size=11)
    real_awards=set(profile.get("permanent_achievements") or ())
    race_awards=set(profile.get("race_permanent_achievements") or ())
    for i,threshold in enumerate(tachograph.CLUBS):
        x=(160,292,415,534,653,765)[i]
        er=threshold in real_awards;ea=threshold in race_awards
        _paste(img,tachograph.club_insignia(threshold,er or ea),(x-53,805,x+53,890))
        _text(img,(x-45,887,x+45,907),tachograph.threshold_key(threshold).upper(),19,italic=True,colour=GOLD if er or ea else MUTED)
        caption="REAL + RACE" if er and ea else "REAL" if er else "RACE" if ea else "LOCKED"
        _text(img,(x-49,907,x+49,925),caption,16,colour=BLUE if er else GOLD if ea else MUTED,sans=True,min_size=10)
    # All 22 existing rank thresholds; status follows the original Real/Race rules,
    # not the reference image and not the single source totals.
    for i,miles in enumerate(tachograph.MILES):
        row,col=divmod(i,6)
        if row<3:cx=(967,1060,1154,1248,1341,1435)[col];yy=(344,455,565)[row]
        else:cx=(1024,1132,1243,1353)[col];yy=683
        earned_real=real is not None and real["miles"]>=miles
        earned_race=race is not None and race["miles"]>=race_threshold(miles)
        race_selected=earned_race and ((race and race["current"]==miles) or not earned_real)
        if race_selected: badge=tachograph.race_badge(miles)
        elif earned_real:badge=tachograph.badge(miles,False)
        elif earned_race:badge=tachograph.race_badge(miles)
        else:badge=tachograph.badge(miles,True)
        _paste(img,badge,(cx-34,yy+8,cx+34,yy+72))
        _text(img,(cx-36,yy+72,cx+36,yy+90),tachograph.threshold_key(miles).upper(),17,colour=GOLD if race_selected else SILVER,italic=True)
        d=ImageDraw.Draw(img)
        for dx,earned,c in ((-11,earned_real,BLUE),(11,earned_race,GOLD)):
            d.ellipse((cx+dx-3,yy+91,cx+dx+3,yy+97),fill=c if earned else "#4d5560",outline="#10141a")
    _text(img,(910,858,1500,884),"CYAN • REAL     /     GOLD • RACE ×1.5",21,colour=GOLD,italic=True,min_size=15)
    hof=str(profile.get("hall_of_fame_tier") or "NOT YET INDUCTED")
    _text(img,(900,884,1520,906),"HALL OF FAME • "+hof.upper(),20,colour=BLUE,sans=True,min_size=13)
    _text(img,(901,906,1520,923),profile.get("career_positions") or "",17,colour=MUTED,sans=True,min_size=11)
    return output(img)

HISTORY_PER_PAGE=4

def history_entries(record):
    data=_source_data(record)
    return tuple(data.get("history") or ()) if data else ()

def history_pages(source,record):
    if source=="haulmp":return 1
    return max(1,(len(history_entries(record))+HISTORY_PER_PAGE-1)//HISTORY_PER_PAGE)

def _stamp(value):
    try:
        dt=datetime.fromisoformat(value)
        if dt.tzinfo:
            return dt.astimezone(timezone.utc).strftime("%d %b %Y"),dt.astimezone(timezone.utc).strftime("%H:%M UTC")
    except (ValueError,TypeError):pass
    return "DATE UNAVAILABLE",""

def render_history(name,source,record,page=0):
    img=_base(source,"back")
    num,display=_driver(name,record)
    status,col=_status(record.get("status"))
    if source=="haulmp":
        _text(img,(1220,106,1520,153),num+" • "+display,38,italic=True,metal=True,min_size=16,numbers=True)
        _text(img,(1220,155,1520,191),_account_line(source,record),23,sans=True,min_size=13)
        report=_public_haulmp(record)
        _text(img,(1082,292,1484,388),_num(report[0]) if report else "UNAVAILABLE",104,colour=GOLD,italic=True,metal=True,min_size=20,numbers=True)
        _text(img,(1026,405,1521,436),"LAST CHECK: "+report[2] + (" • STALE" if report[1] else "") if report else "PUBLIC REPORT UNAVAILABLE",24,italic=True,min_size=14,numbers=True)
        member="CONFIRMED" if record.get("status") in ("Selected — review pending","Verified") else "NOT CONFIRMED"
        owner="VERIFIED" if record.get("status")=="Verified" else "PENDING" if record.get("status")=="Selected — review pending" else "NOT LINKED"
        _text(img,(1307,480,1533,519),member,26,colour=GREEN if member=="CONFIRMED" else MUTED,italic=True,min_size=14)
        _text(img,(1357,543,1533,581),owner,26,colour=GREEN if owner=="VERIFIED" else GOLD,italic=True,min_size=14)
        _text(img,(1366,605,1534,645),"NOT CREDITED",25,colour=MUTED,italic=True,min_size=13)
        _text(img,(240,689,1360,755),"PERSONAL JOB HISTORY NOT AVAILABLE",49,italic=True,metal=True,min_size=22)
        _text(img,(290,765,1298,805),"Secure account ownership is required for verified personal job history." if owner!="VERIFIED" else "No verified private delivery ledger is available yet.",28,italic=True,min_size=16)
        return output(img)
    if source not in ("trucky","trucksbook"):raise ValueError("Unknown source history")
    status,col=connection_badge(record.get("status"),record.get("name"))
    pages=history_pages(source,record)
    page=max(0,min(int(page),pages-1))
    entries=history_entries(record)[page*HISTORY_PER_PAGE:(page+1)*HISTORY_PER_PAGE]
    if source=="trucky":
        _text(img,(438,199,1155,246),num+" • "+display,43,italic=True,metal=True,min_size=18,numbers=True)
        _account_panel(img,(48,802,474,859),source,record,status,col)
        _text(img,(616,898,1065,935),"DRIVEN BEYOND HORIZONS",30,italic=True,metal=True)
        _text(img,(1100,890,1505,937),f"PRIVATE HISTORY • PAGE {page+1}/{pages}",21,colour=MUTED,sans=True,min_size=15)
        for i,j in enumerate(entries):
            y=(283,421,558,697)[i]
            day,time=_stamp(j.get("deliveredAt"))
            _text(img,(545,y+10,789,y+53),day,30,italic=True,min_size=16,numbers=True)
            _text(img,(545,y+54,789,y+86),time,24,italic=True,min_size=13,numbers=True)
            origin=j.get("origin") or "Unknown origin"; dest=j.get("destination") or "Unknown destination"
            _text(img,(814,y+9,1321,y+53),f"{origin} → {dest}".upper(),36,italic=True,align="left",min_size=15)
            _text(img,(814,y+56,1200,y+87)," • ".join(x for x in (j.get("game"),j.get("cargo")) if x),27,italic=True,align="left",min_size=14)
            kind=(j.get("type") or "UNCLASSIFIED").upper()
            _text(img,(1350,y+5,1529,y+46),kind,29,colour=GOLD if kind=="RACE" else BLUE,italic=True,min_size=14)
            _text(img,(1330,y+51,1531,y+94),(_num(j.get("miles"),1)+" mi") if _num(j.get("miles"),1)!="UNAVAILABLE" else "UNAVAILABLE",35,italic=True,metal=True,min_size=16,numbers=True)
        for i in range(len(entries),4):
            y=(283,421,558,697)[i]
            _text(img,(562,y+16,1513,y+94),"NO VERIFIED SOURCE RECEIPTS" if i==0 else "—",34,colour=MUTED,italic=True)
    else:
        _text(img,(543,188,1050,228),num+" • "+display,33,italic=True,metal=True,min_size=16,numbers=True)
        _account_panel(img,(243,877,729,929),source,record,status,col)
        _text(img,(1095,942,1506,966),f"PRIVATE HISTORY • PAGE {page+1}/{pages}",18,colour=MUTED,sans=True,min_size=13)
        for i,j in enumerate(entries):
            y=(246,368,491,614)[i]
            day,time=_stamp(j.get("deliveredAt"))
            _text(img,(521,y+31,650,y+89),"REAL",30,colour=BLUE,italic=True)
            _text(img,(690,y+3,1005,y+29),day+" "+time,22,italic=True,min_size=13,numbers=True)
            origin=j.get("origin") or "Unknown origin";dest=j.get("destination") or "Unknown destination"
            _text(img,(722,y+38,1272,y+75),f"{origin} → {dest}".upper(),36,italic=True,align="left",min_size=15)
            _text(img,(725,y+76,1268,y+106)," • ".join(x for x in (j.get("game"),j.get("cargo")) if x),25,italic=True,align="left",min_size=13)
            _text(img,(1304,y+38,1514,y+92),(_num(j.get("miles"),1)+" mi") if _num(j.get("miles"),1)!="UNAVAILABLE" else "UNAVAILABLE",36,italic=True,metal=True,min_size=16,numbers=True)
        for i in range(len(entries),4):
            y=(246,368,491,614)[i]
            _text(img,(516,y+20,1519,y+95),"NO VERIFIED SOURCE RECEIPTS" if i==0 else "—",32,colour=MUTED,italic=True)
    return output(img)

def output(img):
    out=BytesIO();img.save(out,"PNG",compress_level=6);out.seek(0);return out

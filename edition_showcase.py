"""Four single-road Tacho editions, each with a distinct full rig road scene."""
from PIL import Image,ImageDraw,ImageOps,ImageFilter
from functools import lru_cache
from decimal import ROUND_CEILING
import legacy_cards as a
import tachograph, trailer_catalog
W,H=1584,1113
P={'combined':('#071321','#91dfff','#c6d9ea','#19304b'),
   'trucksbook':('#0a1828','#abd4ff','#c0cbda','#1b344d'),
   'trucky':('#1c161b','#ffc286','#dfa56e','#54301d'),
   'haulmp':('#071e1c','#80f5c6','#a5d4c1','#1f4b40')}

@lru_cache(maxsize=8)
def _metalwork(source,part):
    path=a.ART/'edition-ui'/f'{source}-{part}.webp'
    if not path.is_file():return None
    with Image.open(path) as art:return art.convert('RGB').copy()


def render(name,source,record):
    if not isinstance(source,str) or source not in P:raise ValueError("Unknown Tacho edition")
    dark,accent,trim,shadow=P[source]
    template=a._background(source,'front')
    cv=Image.new('RGB',(W,H),dark);d=ImageDraw.Draw(cv)
    def t(box,v,size=28,**kw):a._text(cv,box,v,size,**kw)
    def readable(box,value,size=27,colour=a.SILVER,align='center',min_size=18):
        # Solid, high contrast upright body type instead of decorative italics.
        t(box,value,size,colour=colour,align=align,sans=True,min_size=min_size)
    def wrapped(box,value,size=25,colour=a.SILVER,align='center'):
        # Use two balanced lines for long names/titles rather than tiny type.
        l,y,r,b=box
        value=' '.join(str(value).split())
        if d.textlength(value,font=a._font(size,sans=True))<=r-l-10:
            readable(box,value,size,colour,align)
            return
        words=value.split()
        if len(words)>1:
            i=min(range(1,len(words)),key=lambda i:max(d.textlength(' '.join(words[:i]),font=a._font(size,sans=True)),d.textlength(' '.join(words[i:]),font=a._font(size,sans=True))))
            mid=(y+b)//2
            readable((l,y,r,mid),' '.join(words[:i]),size,colour,align)
            readable((l,mid,r,b),' '.join(words[i:]),size,colour,align)
        else:
            readable(box,value,size,colour,align)
    def inset(box,opacity=.86):
        # Keep the surrounding carved trim, but put lettering on a calmer
        # opaque colour field; no text ever sits on bright ornament detail.
        l,y,r,b=box
        region=cv.crop(box)
        cv.paste(Image.blend(region,Image.new('RGB',region.size,dark),opacity),(l,y))
        d.rounded_rectangle(box,5,outline=shadow,width=1)
    def plate(box,part='rail',dimming=0):
        # Distinct hand-engraved artwork, never a landscape. This UI art is
        # separate from the complete truck photograph and is wholly opaque.
        panel=_metalwork(source,part)
        if panel is None:return False
        l,y,r,b=box
        texture=panel.resize((r-l,b-y),Image.Resampling.LANCZOS)
        if dimming:
            texture=Image.blend(texture,Image.new('RGB',texture.size,dark),dimming)
        cv.paste(texture,(l,y))
        return True
    def bevel(box,fill=dark):
        x,y,r,b=box
        part='rail' if (b-y)/(r-x)>1.15 else 'plaque'
        if plate(box,part,.15 if part=='rail' else .08):
            # Precise thin foil edge preserves definition and artwork.
            d.rounded_rectangle(box,8,outline=trim,width=1)
            return
        d.polygon([(x,y+12),(x+14,y),(r-14,y),(r,y+12),(r,b-12),(r-14,b),(x+14,b),(x,b-12)],fill=fill,outline=trim,width=2)
        d.line((x+18,y+5,r-18,y+5),fill=accent,width=1)
        d.line((x+18,b-5,r-18,b-5),fill=shadow,width=2)
    def footer_surface():
        d.rectangle((24,880,W-24,1065),fill=dark)
        plate((25,881,W-25,1063),'plaque',.58)
        d.line((24,880,W-24,880),fill=trim,width=3)
    # Single hero road, original geometry untouched.
    key=record.get('truck_key')
    trailer=record.get('trailer_key')
    if not isinstance(key,str) or key not in tachograph.available_trucks():
        key='scania-s-r-next-gen';trailer='auto'
    with Image.open(trailer_catalog.edition_scene_path(key,trailer,source)) as f:
        scene=f.convert('RGB')
    # Edition scenes are original independent full renders. No re-colouring,
    # detached cutouts or competing backdrops; the scene is the sole road.
    layouts={'combined':(375,137,1186),'trucksbook':(23,137,1165),'trucky':(345,200,926),'haulmp':(23,180,1056)}
    x,y,width=layouts[source];height=round(scene.height*width/scene.width)
    hero=scene.resize((width,height),Image.Resampling.LANCZOS);cv.paste(hero,(x,y))
    # No second landscape or duplicated road; the small margin is same-scene
    # atmosphere transitioning into opaque graphic identity & statistics.
    for side in ('left','right'):
        if (side=='left' and x<=23) or (side=='right' and x+width>=W-23):continue
        strip=hero.crop((0,0,3,height) if side=='left' else (width-3,0,width,height)).resize((38,height)).filter(ImageFilter.GaussianBlur(5))
        mask=Image.new('L',(38,1))
        mask.putdata([round(255*(i/37)**2) if side=='left' else round(255*((37-i)/37)**2) for i in range(38)])
        cv.paste(strip,(x-38 if side=='left' else x+width,y),mask.resize(strip.size))
    # Original edition mastheads, resized as a whole only when needed so
    # title lettering and company logo aren't cut off.
    hc=211 if source=='haulmp' else 183
    cv.paste(template.crop((0,0,W,hc)).resize((W,185),Image.Resampling.LANCZOS),(0,0))
    d=ImageDraw.Draw(cv);d.line((29,187,W-30,187),fill=trim,width=2)
    num,display=a._driver(name,record)
    country=tachograph.countries().get(record.get('country_code'),{}).get('name')
    role=record.get('role') or 'A&T DRIVER'
    truck=tachograph.available_trucks()[key].upper()
    tr=trailer_catalog.label(key,trailer).upper()
    data=a._source_data(record);report=a._public_haulmp(record)
    def identity(l,r,top=210,compact=False,right=False):
        # A shared type hierarchy and consistent vertical rhythm, with the
        # identity column placed differently for each collector edition.
        align='center' if right else 'left'
        inset((l-5,top-7,r+5,top+286),.76)
        readable((l,top,r,top+34),num,29,accent,align)
        wrapped((l,top+37,r,top+93),display,39,a.SILVER,align)
        d.line((l+5,top+98,r-5,top+98),fill=trim,width=1)
        wrapped((l,top+103,r,top+155),role,24,accent,align)
        # Show the second assigned title if there is one; the full list is
        # always present in Career Details, independent of the card width.
        extra=tuple(t for t in record.get('staff_titles',()) if t!=role)
        if extra:
            label=extra[0] if len(extra)==1 else f"+{len(extra)} STAFF TITLES • CAREER DETAILS"
            readable((l,top+154,r,top+177),label,19,trim,align,min_size=16)
        if country:
            # Flag and country share the same row on every edition.
            off=14 if extra else 0
            a.flag(cv,(l+6,top+165+off,l+59,top+197 if extra else top+197),record.get('country_code'))
            wrapped((l+66,top+157+off,r,top+205),country.upper(),19,a.SILVER,align)
        else:
            readable((l,top+(178 if extra else 158),r,top+204),'COUNTRY NOT SET',22,a.MUTED,align)
        wrapped((l,top+205,r,top+246),truck,24,a.SILVER,align)
        wrapped((l,top+246,r,top+285),tr,22,accent,align)
    def ranks(l,r,top,progress=False):
        inset((l-4,top-4,r+4,top+(233 if progress else 168)),.78)
        readable((l,top,r,top+29),'COMPANY RANKS',23,trim)
        unit=(r-l)//2
        for i,(rank,race,col) in enumerate(((record.get('real_rank'),False,a.BLUE),(record.get('race_rank'),True,a.GOLD))):
            xx=l+i*unit
            a._rank_art(cv,(xx+4,top+30,xx+unit-4,top+141),rank,race)
            readable((xx,top+142,xx+unit,top+165),'RACE' if race else 'REAL',21,col)
            if progress:
                yy=top+166+i*32
                remaining=('UNAVAILABLE' if rank is None else 'MAX RANK' if rank['target'] is None else
                           f"{int(rank['remaining'].to_integral_value(rounding=ROUND_CEILING)):,} MI LEFT")
                readable((l,yy,l+62,yy+24),'RACE' if race else 'REAL',18,col,'left')
                readable((l+63,yy,r,yy+24),remaining,21,col,'right')
        if progress:
            # Progress text has its entire own row; two unobstructed bars
            # are stacked beneath the corresponding amounts.
            # The shared career reverse retains the full next rank names.
            for i,(rank,col) in enumerate(((record.get('real_rank'),a.BLUE),(record.get('race_rank'),a.GOLD))):
                a._bar(cv,(l+66,top+191+i*32,r-5,top+196+i*32),rank,col)
    def metric(box,label,val,colour=a.SILVER,sub=None):
        bevel(box)
        l,yy,r,b=box
        tall=b-yy>140
        pad=14 if tall else max(18,round((r-l)*.13))
        # Keep ornaments at the edges, make the numerical field easy to read.
        inset((l+pad,yy+8,r-pad,b-8),.83)
        readable((l+pad,yy+11,r-pad,yy+(49 if tall else 36)),label,26,trim)
        t((l+pad,yy+(52 if tall else 36),r-pad,b-(22 if tall else 25 if sub else 10)),val,72,colour=colour,sans=True,min_size=23)
        if sub:readable((l+pad,b-27,r-pad,b-8),sub,19,accent,min_size=15)
    def account(y0=987):
        status,col=a.connection_badge(record.get('status'),record.get('name'))
        a._account_panel(cv,(52,y0,1532,y0+61),source,record,status,col)
    # Different editorial architecture for every platform, retaining the
    # same selected vehicle and a wholly physically coherent road.
    if source=='combined':
        # Collector's framed credential rail with paired rank insignia.
        bevel((37,204,350,866));identity(62,328,307,compact=True)
        ranks(65,322,595,True)
        footer_surface()
        metrics=[('REAL MILES',a._num(record.get('real')),a.SILVER,None),('RACE MILES',a._num(record.get('race')),a.GOLD,None),('HAULMP MILES',a._num(report[0]) if report else 'UNAVAILABLE',a.GREEN,("SEPARATE TRACKER"+(" • STALE" if report[1] else "")) if report else "TRACKER UNAVAILABLE")]
        for i,(label,val,col,sub) in enumerate(metrics):
            l=37+i*505;metric((l,889,l+499,986),label,val,col,sub)
        rail=_metalwork(source,'rail')
        if rail:
            field=rail.crop((int(rail.width*.20),int(rail.height*.35),int(rail.width*.80),int(rail.height*.70))).resize((1518,75),Image.Resampling.LANCZOS)
            cv.paste(field,(33,990));d.line((33,990,1551,990),fill=trim,width=1);d.line((33,1065,1551,1065),fill=trim,width=1)
        for i,key in enumerate(('Steam','Discord','TrucksBook','Trucky','HaulMP','Drivers Hub')):
            xx=39+i*251;status=record.get('connections',{}).get(key)
            nm=a._account_name(record.get('connection_names',{}).get(key))
            label,col=a.connection_badge(status,nm)
            if i:d.line((xx-3,995,xx-3,1059),fill=shadow,width=2)
            readable((xx,990,xx+244,1015),key.upper(),23,accent)
            t((xx,1015,xx+244,1042),nm or ('LINKED PROFILE' if key=='Drivers Hub' and status=='Connected' else '—' if status in (None,'Not linked','Status unavailable') else 'NAME UNAVAILABLE'),26,sans=True,min_size=17)
            readable((xx,1041,xx+244,1064),label,22,col,min_size=17)
    elif source=='trucksbook':
        # Logistics roadbook: right-hand record / identification, silver
        # spine lines and a stacked rank plate. Photo opens on the left.
        bevel((1199,203,1549,866))
        for xx in (1207,1212,1536,1541):d.line((xx,236,xx,834),fill=shadow,width=1)
        identity(1226,1522,302,compact=True,right=True);ranks(1242,1510,609)
        footer_surface()
        metric((39,889,787,982),'REAL MILES',a._num(data.get('real') if data else None))
        metric((797,889,1545,982),'COMPLETED JOBS',a._num(data.get('jobs') if data else None))
        status,col=a.connection_badge(record.get('status'),record.get('name'))
        a._account_panel(cv,(48,994,799,1054),source,record,status,col)
        t((810,994,1537,1024),'HISTORICAL A&T SOURCE RECORDS' if record.get('scope')=='historical_source' and data else 'A&T CREDITED SOURCE RECORDS' if record.get('scope')=='at_credited' else 'ACCEPTED SOURCE RECORDS' if record.get('status')=='Verified' else 'MILEAGE VERIFICATION PENDING' if record.get('status') in ('Linked — verification pending','Pending verification') else 'NO CONNECTED SOURCE RECORDS',25,colour=trim,sans=True)
        t((810,1026,1537,1055),'RACE NOT TRACKED BY THIS SOURCE',19,colour=accent,sans=True)
    elif source=='trucky':
        # Amber motorsport telemetry, rig centred with data rails on both
        # sides; asymmetrical angular dash and horizontal account plinth.
        bevel((38,203,328,865));identity(58,308,292,compact=True)
        ranks(61,305,590)
        for i,(label,val,col) in enumerate((('REAL MILES',a._num(data.get('real') if data else None),a.SILVER),('RACE MILES',a._num(data.get('race') if data else None),a.GOLD),('JOBS',a._num(data.get('jobs') if data else None),a.SILVER))):
            yy=218+i*202
            metric((1282,yy,1548,yy+174),label,val,col)
            # amber telemetry trace applies to data rail, never the road.
            for j in range(4):
                px=1291+j*53;d.line((px,yy+164,px+17,yy+153),fill=shadow,width=2)
        # Turn the below-photo letterbox into an intentional engraved
        # caption band, while preserving the full road scene and all wheels.
        bevel((351,824,1266,866))
        inset((390,830,1227,860),.87)
        readable((401,829,1216,861),'A&T DRIVER TELEMETRY',24,accent)
        footer_surface()
        readable((41,890,1545,934),'TRUCKY MILEAGE TRACKER',33,accent)
        account(936)
        t((45,1000,1539,1026),'HISTORICAL A&T SOURCE RECORDS' if record.get('scope')=='historical_source' and data else 'ACCEPTED SOURCE RECORDS' if record.get('status')=='Verified' else 'MILEAGE VERIFICATION PENDING' if record.get('status') in ('Linked — verification pending','Pending verification') else 'NO CONNECTED SOURCE RECORDS',23,colour=trim,sans=True)
        t((45,1030,1539,1058),'SOURCE TOTALS MAY OVERLAP COMBINED',20,colour=accent,sans=True)
    else:
        # HaulMP: green convoy compass (from real edition ornament) and
        # one mileage counter, never artificial Real/Race classifications.
        bevel((1093,203,1549,866));identity(1125,1518,279,compact=True,right=True)
        # The rail artwork already contains the engraved convoy compass.
        # Put the public mileage in its own green foil plaque above it,
        # without obscuring or duplicating the compass.
        bevel((1132,609,1510,751))
        inset((1150,619,1492,741),.86)
        readable((1170,624,1472,650),'MILES DRIVEN',27,trim)
        t((1170,652,1472,709),a._num(report[0]) if report else 'UNAVAILABLE',70,colour=a.GREEN,sans=True,min_size=23)
        t((1155,712,1487,738),("HAULMP REPORTED TOTAL"+(" • STALE" if report[1] else "")) if report else 'TRACKER UNAVAILABLE',19,sans=True,min_size=16)
        footer_surface()
        readable((46,889,1540,936),'HAULMP TOTAL MILEAGE TRACKER',33,accent)
        account(940)
        t((46,1003,1540,1033),'HAULMP REPORTED MILES • A&T TRACKER',25,colour=trim,sans=True)
        t((46,1035,1540,1060),'SEPARATE HAULMP TOTAL • NOT COMBINED WITH REAL / RACE',20,colour=accent,sans=True)
    # Reuse the original metallic Celtic frame edges and motto; never copy
    # the scenic interior. Preserve every title/brand at full visual width.
    # Only the artwork's corner engravings are borrowed for the footer.
    # The original motto is not cropped/repeated under our new typesetting.
    d.rectangle((0,H-47,W,H),fill=dark)
    for l,r in ((0,300),(W-300,W)):
        cv.paste(template.crop((l,930,r,993)).resize((r-l,47),Image.Resampling.LANCZOS),(l,H-47))
    d=ImageDraw.Draw(cv)
    d.line((25,H-47,W-25,H-47),fill=trim,width=2)
    d.line((25,H-5,W-25,H-5),fill=trim,width=1)
    if source=='combined':
        # Two independent footer columns; target never overlays corner art.
        inset((290,H-43,830,H-8),.94)
        inset((842,H-43,1516,H-8),.94)
        t((300,H-42,820,H-9),'DRIVEN BEYOND HORIZONS',27,italic=True,metal=True)
        readable((852,H-42,1506,H-9),'MODS MILEAGE TARGET MET' if record.get('eligible_mileage') else 'MODS: 40K COMBINED REAL OR 60K TRUCKY RACE',22,a.GOLD,min_size=18)
    else:
        inset((430,H-43,1154,H-8),.94)
        t((440,H-42,1144,H-9),'DRIVEN BEYOND HORIZONS',28,italic=True,metal=True)
    cv.paste(template.crop((0,183,24,920)).resize((24,H-50-185),Image.Resampling.LANCZOS),(0,185))
    cv.paste(template.crop((W-24,183,W,920)).resize((24,H-50-185),Image.Resampling.LANCZOS),(W-24,185))
    return cv

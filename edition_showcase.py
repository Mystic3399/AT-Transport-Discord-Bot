"""Four single-road Tacho editions, each with a distinct full rig road scene."""
from PIL import Image,ImageDraw,ImageOps,ImageFilter
from functools import lru_cache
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
    def rect(box,fill=dark,outline=trim,radius=7,width=2):d.rounded_rectangle(box,radius,fill=fill,outline=outline,width=width)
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
    layouts={'combined':(375,137,1186),'trucksbook':(23,137,1165),'trucky':(272,200,1040),'haulmp':(23,180,1056)}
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
        # engraved credential column; role/country are separate from the rig.
        align='center' if right else 'left';f=24 if compact else 29
        t((l,top,r,top+39),num,34 if compact else 40,colour=accent,metal=True,italic=True,numbers=True,align=align)
        t((l,top+41,r,top+103),display,48 if compact else 61,metal=True,italic=True,align=align,min_size=16)
        d.line((l+5,top+108,r-5,top+108),fill=trim,width=1)
        t((l,top+112,r,top+155),role,f,colour=accent,italic=True,align=align,min_size=13)
        if country:
            flagx=(l+r)//2-31 if right else l+8
            a.flag(cv,(flagx,top+161,flagx+62,top+199),record.get('country_code'))
            if right:
                t((l,top+202,r,top+238),country.upper(),f,italic=True,min_size=13)
            else:t((l+75,top+161,r,top+200),country.upper(),f,italic=True,align='left',min_size=12)
        else:t((l,top+161,r,top+200),'COUNTRY NOT SET',f,italic=True,align=align,min_size=13)
        off=42 if right else 0
        t((l,top+217+off,r,top+249+off),truck,f,metal=True,italic=True,align=align,min_size=13)
        t((l,top+250+off,r,top+288+off),tr,23,colour=accent,italic=True,align=align,min_size=12)
    def ranks(l,r,top,progress=False):
        t((l,top,r,top+32),'COMPANY RANKS',25,colour=trim,italic=True,metal=True)
        unit=(r-l)//2
        for i,(rank,race,col) in enumerate(((record.get('real_rank'),False,a.BLUE),(record.get('race_rank'),True,a.GOLD))):
            xx=l+i*unit
            a._rank_art(cv,(xx+3,top+35,xx+unit-3,top+35+unit),rank,race)
            if progress:
                t((xx,top+unit+36,xx+unit,top+unit+60),a._remaining(rank),18,colour=col,italic=True,min_size=10)
                a._bar(cv,(xx+7,top+unit+62,xx+unit-7,top+unit+72),rank,col)
    def metric(box,label,val,colour=a.SILVER,sub=None):
        bevel(box)
        l,yy,r,b=box
        pad=max(12,round((r-l)*.17))
        tall=b-yy>140
        t((l+pad,yy+(22 if tall else 11),r-pad,yy+(48 if tall else 36)),label,24,colour=trim,italic=True,metal=True,min_size=13)
        t((l+pad,yy+52 if tall else yy+31 if sub else yy+38,r-pad,b-(24 if tall else 26 if sub else 14)),val,80,colour=colour,metal=True,italic=True,numbers=True,min_size=20)
        if sub:t((l+pad,b-27,r-pad,b-10),sub,16,colour=accent,sans=True,min_size=11)
    def account(y0=987):
        status,col=a.connection_badge(record.get('status'),record.get('name'))
        a._account_panel(cv,(52,y0,1532,y0+61),source,record,status,col)
    # Different editorial architecture for every platform, retaining the
    # same selected vehicle and a wholly physically coherent road.
    if source=='combined':
        # Collector's framed credential rail with paired rank insignia.
        bevel((37,204,350,866));identity(62,328,307,compact=True)
        ranks(65,322,599,True)
        footer_surface()
        metrics=[('REAL MILES',a._num(record.get('real')),a.SILVER,None),('RACE MILES',a._num(record.get('race')),a.GOLD,None),('HAULMP MILES',a._num(report[0]) if report else 'UNAVAILABLE',a.GREEN,("PUBLIC / NOT CREDITED"+(" • STALE" if report[1] else "")) if report else "PUBLIC REPORT UNAVAILABLE")]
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
            t((xx,992,xx+244,1014),key.upper(),21,colour=accent,sans=True)
            t((xx,1014,xx+244,1037),nm or ('LINKED PROFILE' if key=='Drivers Hub' and status=='Connected' else '—' if status in (None,'Not linked','Status unavailable') else 'NAME UNAVAILABLE'),24,sans=True,min_size=13)
            t((xx,1038,xx+244,1060),label,18,colour=col,sans=True,min_size=11)
    elif source=='trucksbook':
        # Logistics roadbook: right-hand record / identification, silver
        # spine lines and a stacked rank plate. Photo opens on the left.
        bevel((1199,203,1549,866))
        for xx in (1207,1212,1536,1541):d.line((xx,236,xx,834),fill=shadow,width=1)
        identity(1226,1522,302,compact=True,right=True);ranks(1242,1510,625)
        footer_surface()
        metric((39,889,787,982),'REAL MILES',a._num(data.get('real') if data else None))
        metric((797,889,1545,982),'COMPLETED JOBS',a._num(data.get('jobs') if data else None))
        status,col=a.connection_badge(record.get('status'),record.get('name'))
        a._account_panel(cv,(48,994,799,1054),source,record,status,col)
        t((810,994,1537,1024),'A&T CREDITED SOURCE RECORDS' if record.get('scope')=='at_credited' else 'ACCEPTED SOURCE RECORDS' if record.get('status')=='Verified' else 'MILEAGE VERIFICATION PENDING' if record.get('status') in ('Linked — verification pending','Pending verification') else 'NO CONNECTED SOURCE RECORDS',25,colour=trim,italic=True)
        t((810,1026,1537,1055),'RACE NOT TRACKED BY THIS SOURCE',19,colour=accent,sans=True)
    elif source=='trucky':
        # Amber motorsport telemetry, rig centred with data rails on both
        # sides; asymmetrical angular dash and horizontal account plinth.
        bevel((38,203,269,865));identity(59,249,292,compact=True)
        ranks(60,247,590)
        for i,(label,val,col) in enumerate((('REAL MILES',a._num(data.get('real') if data else None),a.SILVER),('RACE MILES',a._num(data.get('race') if data else None),a.GOLD),('JOBS',a._num(data.get('jobs') if data else None),a.SILVER))):
            yy=218+i*202
            metric((1321,yy,1548,yy+174),label,val,col)
            # amber telemetry trace applies to data rail, never the road.
            for j in range(4):
                px=1329+j*53;d.line((px,yy+164,px+17,yy+153),fill=shadow,width=2)
        footer_surface()
        t((41,890,1545,934),'EMBER VELOCITY  •  DRIVER TELEMETRY',38,colour=accent,metal=True,italic=True)
        account(936)
        t((45,1000,1539,1026),'ACCEPTED SOURCE RECORDS' if record.get('status')=='Verified' else 'MILEAGE VERIFICATION PENDING' if record.get('status') in ('Linked — verification pending','Pending verification') else 'NO CONNECTED SOURCE RECORDS',23,colour=trim,italic=True)
        t((45,1030,1539,1058),'SOURCE TOTALS MAY OVERLAP COMBINED',20,colour=accent,sans=True)
    else:
        # HaulMP: green convoy compass (from real edition ornament) and
        # one mileage counter, never artificial Real/Race classifications.
        bevel((1093,203,1549,866));identity(1125,1518,279,compact=True,right=True)
        # The rail artwork already contains the engraved convoy compass.
        # Put the public mileage in its own green foil plaque above it,
        # without obscuring or duplicating the compass.
        bevel((1132,609,1510,751))
        t((1170,624,1472,650),'MILES DRIVEN',27,metal=True,italic=True)
        t((1170,652,1472,709),a._num(report[0]) if report else 'UNAVAILABLE',75,colour=a.GREEN,metal=True,italic=True,numbers=True,min_size=18)
        t((1155,712,1487,738),("PUBLIC REPORTED TOTAL"+(" • STALE" if report[1] else "")) if report else 'PUBLIC REPORT UNAVAILABLE',17,sans=True,min_size=10)
        footer_surface()
        t((46,889,1540,936),'A&T CONVOY  •  HAULMP MULTIPLAYER',38,colour=accent,metal=True,italic=True)
        account(940)
        t((46,1003,1540,1033),'PUBLIC MILES • OWNERSHIP PENDING • NO CREDIT' if record.get('status')=='Selected — review pending' else 'PUBLIC MILES NOT CREDITED',25,colour=trim,italic=True)
        t((46,1035,1540,1060),'NO REAL / RACE MILEAGE CLASSIFICATION',20,colour=accent,sans=True)
    # Reuse the original metallic Celtic frame edges and motto; never copy
    # the scenic interior. Preserve every title/brand at full visual width.
    # Only the artwork's corner engravings are borrowed for the footer.
    # The original motto is not cropped/repeated under our new typesetting.
    d.rectangle((0,H-50,W,H),fill=dark)
    for l,r in ((0,355),(W-355,W)):
        cv.paste(template.crop((l,930,r,993)).resize((r-l,50),Image.Resampling.LANCZOS),(l,H-50))
    d=ImageDraw.Draw(cv)
    d.line((354,H-46,W-355,H-46),fill=trim,width=1)
    d.line((354,H-5,W-355,H-5),fill=trim,width=1)
    d.rounded_rectangle((480,H-40,1104,H-12),7,fill=dark,outline=trim,width=1)
    t((489,H-40,1095,H-13),'DRIVEN BEYOND HORIZONS',24,italic=True,metal=True)
    if source=='combined':
        t((1175,H-44,1549,H-14),'MODS MILEAGE TARGET MET' if record.get('eligible_mileage') else 'MODS: 40K COMBINED REAL OR 60K TRUCKY RACE',17,colour=a.GOLD,sans=True,min_size=11)
    cv.paste(template.crop((0,183,24,920)).resize((24,H-50-185),Image.Resampling.LANCZOS),(0,185))
    cv.paste(template.crop((W-24,183,W,920)).resize((24,H-50-185),Image.Resampling.LANCZOS),(W-24,185))
    return cv

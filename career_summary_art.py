"""A&T Legacy Collection career record, composed from live career data."""
from io import BytesIO
from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError
import tachograph
import legacy_cards as art

SIZE=(1000,620)

def render(data,avatar=None):
    # Use the matching Nordic Legacy scenery and frame, not a demo card.
    master=art._background('combined','front')
    scene=master.crop((640,174,1536,693))
    canvas=ImageOps.fit(scene,SIZE,Image.Resampling.LANCZOS).convert('RGB')
    canvas=Image.blend(canvas,Image.new('RGB',SIZE,'#04111e'),.48)
    d=ImageDraw.Draw(canvas)
    def text(box,value,size=26,**kw):
        art._text(canvas,box,value,size,**kw)
    # Dark lacquer bands preserve legibility; engraved chrome and gold trim.
    d.rounded_rectangle((17,17,983,603),22,outline='#b6c3ca',width=3)
    d.rounded_rectangle((23,23,977,597),18,outline='#61798b',width=1)
    d.rounded_rectangle((30,30,970,110),12,fill='#071421',outline='#c1b395',width=2)
    with Image.open(tachograph.ART/'company-logo.webp') as logo:art._paste(canvas,logo,(40,35,218,105))
    text((235,37,949,77),'LEGACY CAREER RECORD',43,metal=True,italic=True)
    text((240,77,945,104),'A&T TRANSPORT LTD  •  DRIVEN BEYOND HORIZONS',17,colour=art.BLUE,sans=True)
    d.rounded_rectangle((34,123,533,307),13,fill='#0b1b2c',outline='#8396a4',width=2)
    d.line((213,150,520,150),fill='#b8a27b',width=1)
    # Truck remains a real, selected A&T fleet asset.
    road=ImageOps.fit(master.crop((690,370,1536,693)),(432,191),Image.Resampling.LANCZOS)
    canvas.paste(road,(536,123))
    d.rounded_rectangle((535,122,969,315),8,outline='#b9b09c',width=2)
    truck=art._vehicle(canvas,{'truck_key':data.get('truckKey')},(543,126,961,287))
    d.rounded_rectangle((562,292,942,314),5,fill='#081421',outline='#8396a4',width=1)
    text((563,293,941,314),truck,17,italic=True,colour=art.SILVER)
    face=None
    if avatar:
        try:
            with Image.open(BytesIO(avatar)) as source:
                if source.width*source.height<=16777216:
                    face=ImageOps.fit(source.convert('RGBA'),(150,150),Image.Resampling.LANCZOS)
        except (UnidentifiedImageError,OSError,ValueError):pass
    d.ellipse((35,134,200,299),fill='#091f32',outline='#dbbd82',width=3)
    d.ellipse((40,139,195,294),outline='#b9d7e6',width=2)
    if face:
        mask=Image.new('L',(150,150));ImageDraw.Draw(mask).ellipse((0,0,149,149),fill=255)
        canvas.paste(face,(42,141),mask)
    else:
        text((42,141,192,291),str(data.get('name') or 'A')[0].upper(),64,metal=True)
    text((210,124,520,150),'DRIVER '+(data.get('driverNumber') or '—'),22,colour=art.BLUE,italic=True,align='left')
    text((207,157,524,207),str(data.get('name') or 'Driver').upper(),46,metal=True,italic=True,align='left',min_size=13)
    text((209,209,524,243),str(data.get('role') or 'DRIVER').upper(),24,italic=True,align='left')
    text((210,247,523,272),str(data.get('division') or 'Transport').upper()+' DIVISION',18,colour=art.GOLD,align='left',sans=True)
    code=data.get('countryCode')
    if code in tachograph.countries():
        art.flag(canvas,(215,276,251,300),code)
        text((256,275,523,301),tachograph.countries()[code]['name'].upper(),19,italic=True,align='left')
    def number(v):return art._num(v)
    def miles(v):return number(v)+(' MI' if v is not None else '')
    rows=[
      [('REAL MILES',number(data.get('realMiles')),art.BLUE),('TRUCKY RACE',number(data.get('raceMiles')),art.GOLD),('MONTHLY REAL',number(data.get('monthlyRealMiles'))+' / 10,000',art.BLUE)],
      [('RECORDED BEST MONTH',miles(data.get('bestMonthMiles')),art.SILVER),('LONGEST REAL JOB',miles(data.get('longestJob')),art.SILVER),('TARGET STREAK',number(data.get('targetStreak'))+' MONTHS',art.SILVER)]
    ]
    for row,cells in enumerate(rows):
        for col,(label,value,accent) in enumerate(cells):
            x=34+col*313;y=329+row*101
            d.rounded_rectangle((x,y,x+305,y+94),11,fill='#091827',outline='#b9b09c',width=2)
            d.rounded_rectangle((x+5,y+5,x+300,y+89),7,outline='#36566a',width=1)
            d.line((x+20,y+31,x+285,y+31),fill='#536e80',width=1)
            text((x+12,y+8,x+293,y+31),label,18,colour=accent,sans=True)
            text((x+12,y+37,x+293,y+86),value,43,colour=accent,metal=True,italic=True,numbers=True)
    monthly=data.get('monthlyPosition');all_time=data.get('allTimePosition')
    positions='MONTHLY '+(f'#{monthly}' if monthly else '—')+'  •  ALL-TIME '+(f'#{all_time}' if all_time else '—')
    d.rounded_rectangle((34,535,966,575),8,fill='#0a1929',outline='#b9b09c',width=1)
    text((46,540,527,572),positions,22,colour=art.BLUE,italic=True,align='left')
    try:percent=round(data.get('targetPercent') or 0)
    except (ValueError,TypeError,OverflowError):percent=None
    text((535,540,954,572),f'{percent}% OF MONTHLY TARGET' if percent is not None else 'TARGET UNAVAILABLE',21,colour=art.GOLD,italic=True,align='right')
    text((244,581,756,599),'TOGETHER WE DRIVE  •  TOGETHER WE CONQUER',13,colour=art.SILVER,sans=True)
    return art.output(canvas)

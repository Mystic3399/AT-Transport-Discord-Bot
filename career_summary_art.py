"""A&T career summary artwork assembled from real profile data and existing assets."""
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError
import tachograph

ROOT=Path(__file__).resolve().parent
THEME=ROOT/'assets/tachograph/career-theme'
SIZE=(1000,620)
FONT=ROOT/'assets/profile/fonts/LiberationSans-Bold.ttf'

def render(data,avatar=None):
    truck=data.get('truckKey')
    path=tachograph.ART/'landscapes'/f'{truck}.webp' if truck in tachograph.available_trucks() else THEME/'aurora-cover.webp'
    with Image.open(path) as source:
        canvas=Image.new('RGBA',SIZE,'#031624')
        banner=source.convert('RGBA').resize((1000,334),Image.Resampling.LANCZOS)
        canvas.alpha_composite(banner,(0,0))
    canvas.alpha_composite(Image.new('RGBA',SIZE,(2,14,26,202)))
    draw=ImageDraw.Draw(canvas)
    draw.rounded_rectangle((4,4,995,615),24,outline='#92e9ff',width=3)
    draw.rounded_rectangle((12,12,987,607),19,outline='#1c6c91',width=2)
    def text(x,y,value,size=24,colour='#effbff',width=None):
        value=' '.join(str(value or '').split())
        f=lambda:ImageFont.truetype(str(FONT),size)
        while width and size>17 and draw.textlength(value,font=f())>width:size-=1
        if width and draw.textlength(value,font=f())>width:
            while value and draw.textlength(value+'…',font=f())>width:value=value[:-1]
            value+='…'
        draw.text((x+1,y+2),value,font=f(),fill='#000c17')
        draw.text((x,y),value,font=f(),fill=colour)
    def picture(image,box):
        x,y,w,h=box;layer=ImageOps.contain(image.convert('RGBA'),(w,h),Image.Resampling.LANCZOS)
        canvas.alpha_composite(layer,(x+(w-layer.width)//2,y+(h-layer.height)//2))
    with Image.open(tachograph.ART/'company-logo.webp') as logo:picture(logo,(32,20,190,84))
    text(250,31,'DRIVER CAREER RECORD',38,width=710)
    text(253,78,'A&T TRANSPORT LTD · DRIVEN BEYOND HORIZONS',16,'#85dff4',width=700)
    draw.line((35,115,965,115),fill='#42bad9',width=2)
    face=None
    if avatar:
        try:
            with Image.open(BytesIO(avatar)) as source:
                if source.width*source.height<=16777216:
                    face=ImageOps.fit(source.convert('RGBA'),(150,150),Image.Resampling.LANCZOS)
        except (UnidentifiedImageError,OSError,ValueError):pass
    draw.ellipse((36,135,198,297),fill='#144863',outline='#80e6ff',width=3)
    if face:
        mask=Image.new('L',(150,150));ImageDraw.Draw(mask).ellipse((0,0,149,149),fill=255)
        canvas.paste(face,(42,141),mask)
    else:
        text(89,181,str(data.get('name') or 'A')[0].upper(),58)
    text(226,140,'DRIVER '+(data.get('driverNumber') or '—'),21,'#81dff4')
    text(225,173,data.get('name','Driver').upper(),47,width=720)
    text(227,231,data.get('role','DRIVER'),23,width=720)
    text(227,268,data.get('division','Transport').upper()+' DIVISION',19,'#ffcd6d',width=600)
    def number(v):return f'{int(v):,}' if v is not None else 'Unavailable'
    rows=[
        [('REAL MILES',number(data.get('realMiles')),'#8ce3f9'),('TRUCKY RACE',number(data.get('raceMiles')),'#ffd078'),('MONTHLY REAL',number(data.get('monthlyRealMiles'))+' / 10,000','#8ce3f9')],
        [('RECORDED BEST MONTH',number(data.get('bestMonthMiles'))+' MI','#d4efff'),('LONGEST REAL JOB',number(data.get('longestJob'))+' MI','#d4efff'),('TARGET STREAK',str(data.get('targetStreak',0))+' MONTHS','#d4efff')],
    ]
    for row,cells in enumerate(rows):
        for col,(label,value,accent) in enumerate(cells):
            x=35+col*315;y=324+row*108
            draw.rounded_rectangle((x,y,x+300,y+94),9,fill='#06243b',outline='#3d9cbb' if col!=1 or row else '#c3a057',width=2)
            text(x+14,y+13,label,17,accent,width=270)
            text(x+14,y+42,value,32, width=270)
    monthly=data.get('monthlyPosition');all_time=data.get('allTimePosition')
    positions='MONTHLY '+(f'#{monthly}' if monthly else '—')+'   ·   ALL-TIME '+(f'#{all_time}' if all_time else '—')
    text(38,554,positions,20,'#9deaff',width=620)
    text(690,555,f"{round(data.get('targetPercent',0))}% OF TARGET",18,'#ffd078',width=270)
    text(330,588,'DRIVEN BEYOND HORIZONS',13,'#b8d9eb',width=600)
    output=BytesIO();canvas.convert('RGB').save(output,'PNG',optimize=True);output.seek(0);return output

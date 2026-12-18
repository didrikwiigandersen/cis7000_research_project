"""Figure 3, additional seconds saved at each doubling of CPU allocation."""
from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfbase.pdfmetrics import stringWidth
import math


def draw_returns(gains, path):
    series=[[row[name] for row in gains] for name in ('jq_seconds_saved','yaml_cpp_seconds_saved')]
    NS=[1,2,4,8,16,32,64]
    W,H=460.8,161
    c=Canvas(str(path),pagesize=(W,H),invariant=1,pageCompression=1)
    c.setTitle('Estimated workflow time saved at each doubling of CPU cores for C3 repairs')
    c.setAuthor('Didrik Wiig-Andersen')
    def label(x,y,s,size=9,angle=0,align="center"):
        c.saveState()
        c.translate(x,y)
        c.rotate(angle)
        c.setFillGray(0)
        c.setFont('Times-Roman',size)
        {'left':c.drawString, 'center':c.drawCentredString, 'right':c.drawRightString}[align](0,0,str(s))
        c.restoreState()
    def bar(x,base,w,h,j):
        c.saveState()
        c.setFillGray(1)
        c.rect(x,base,w,h,stroke=0,fill=1)
        clip=c.beginPath()
        clip.rect(x,base,w,h)
        c.clipPath(clip,stroke=0,fill=0)
        c.setFillGray(0)
        if j==0:
            pitch=3.2
            dots=c.beginPath()
            for r in range(math.ceil(h/2.7)+1):
                for i in range(-1,math.ceil(w/pitch)+1):
                    dots.circle(x+(i+.5*(r%2)+.5)*pitch,base+1.3+r*2.7,.4)
            c.drawPath(dots,fill=1,stroke=0)
        else:
            c.setLineWidth(.48)
            lines=c.beginPath()
            for i in range(-math.ceil(h/3.7)-1,math.ceil(w/3.7)+1):
                p=x+i*3.7+.55
                lines.moveTo(p,base)
                lines.lineTo(p+h,base+h)
            c.drawPath(lines,fill=0,stroke=1)
        c.restoreState()
        c.setStrokeGray(0)
        c.setLineWidth(.48)
        c.rect(x,base,w,h,fill=0,stroke=1)
    left,right=32,W-3
    m=(left+right)/2
    zero=42
    scale=2.45
    title=['jq (1 recording)','yaml-cpp (2 recordings)']
    lengths=[16+stringWidth(t,'Times-Roman',8.7) for t in title]
    x=m-(sum(lengths)+16)/2
    for j,t in enumerate(title):
        bar(x,150,12,8,j)
        label(x+16,151,t,8.7,align='left')
        x+=lengths[j]+16
    for k in [0,10,20,30,40]:
        y=zero+scale*k
        if k:
            c.setStrokeGray(.8)
            c.setLineWidth(.34)
            c.line(left,y,right,y)
        c.setStrokeGray(0)
        c.setLineWidth(.55)
        c.line(left-2.6,y,left,y)
        label(left-5.5,y-2.6,k,8.4,align='right')
    c.setLineWidth(.7)
    c.line(left,zero-4,left,zero+scale*40+1)
    label(8.3,88,'Estimated time saved (s)',9.3,angle=90)
    slot=(right-left)/6
    for i,(a,b) in enumerate(zip(NS,NS[1:])):
        center=left+slot*(i+.5)
        for j in (0,1):
            x=center+(-12.6 if j==0 else 12.6)
            v=series[j][i]
            y=zero+scale*v
            bar(x-10.6,min(zero,y),21.2,abs(v)*scale,j)
            txt=f'{v:.2f}'.replace('-','\u2212')
            pos=y+2.8 if v>0 else y-8.6
            box=stringWidth(txt,'Times-Roman',8.25)+2
            c.setFillGray(1)
            c.rect(x-box/2,pos-1,box,8,stroke=0,fill=1)
            label(x,pos,txt,8.25)
        label(center,17.5,f'{a} to {b}',8.9)
    c.setLineWidth(.71)
    c.setStrokeGray(0)
    c.line(left,zero,right,zero)
    label(m,3.3,'Increase in physical CPU cores',9.3)
    c.showPage()
    c.save()

"""Draw the four latency series in Figures 1, 2 and 5 with vector hatching."""
import math
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from .analyze import CORES, LEVELS, subset

W=460.8  # 6.4 inches at 72 PDF points per inch
FONT="Times-Roman"

def label(c,x,y,s,size=9,align="center",angle=0):
    c.saveState()
    c.translate(x,y)
    c.rotate(angle)
    c.setFillGray(0)
    c.setFont(FONT,size)
    fn={"center":c.drawCentredString,"right":c.drawRightString,"left":c.drawString}[align]
    fn(0,0,str(s))
    c.restoreState()

def bar(c,x,y,w,h,style):
    # Draw actual vector marks so printing needs no color or raster patterns.
    c.saveState()
    c.setFillGray(1)
    c.rect(x,y,w,h,stroke=0,fill=1)
    clip=c.beginPath()
    clip.rect(x,y,w,h)
    c.clipPath(clip,stroke=0,fill=0)
    c.setFillGray(0)
    c.setStrokeGray(0)
    if style=="dot":
        pitch=3.25
        dots=c.beginPath()
        for j in range(math.ceil(h/2.7)+1):
            for i in range(-1,math.ceil(w/pitch)+1):
                dots.circle(x+(i+.5*(j%2)+.5)*pitch,y+1.3+j*2.7,.395)
        c.drawPath(dots,fill=1,stroke=0)
    elif style in ("horiz","vertical"):
        c.setLineWidth(.5)
        if style=="horiz":
            for i in range(math.ceil(h/2.8)):
                c.line(x,y+1.4+i*2.8,x+w,y+1.4+i*2.8)
        else:
            for i in range(3):
                c.line(x+w*(i+.5)/3,y,x+w*(i+.5)/3,y+h)
    else:
        crossed=style=="cross"
        period=3.88 if crossed else 3.55
        c.setLineWidth(.47 if crossed else .50)
        lines=c.beginPath()
        for i in range(-math.ceil(h/period)-1,math.ceil(w/period)+1):
            a=i*period+.55
            lines.moveTo(x+a,y)
            lines.lineTo(x+a+h,y+h)
            if crossed:
                lines.moveTo(x+w-a,y)
                lines.lineTo(x+w-a-h,y+h)
        c.drawPath(lines,fill=0,stroke=1)
    c.restoreState()
    c.setStrokeGray(0)
    c.setLineWidth(.49)
    c.rect(x,y,w,h,fill=0,stroke=1)

def legend(c,y,entries,center):
    marker=12
    gap=12
    size=8.5
    widths=[marker+4+stringWidth(text,FONT,size) for _,text in entries]
    left=center-(sum(widths)+gap*(len(entries)-1))/2
    for (style,text),width in zip(entries,widths):
        bar(c,left,y,marker,8,style)
        label(c,left+marker+4,y+1,text,size,"left")
        left+=width+gap

def frame(file,title,height,bottom,top,limit,ticks,ylabel,key):
    c=Canvas(str(file),pagesize=(W,height),invariant=1,pageCompression=1)
    c.setAuthor("Didrik Wiig-Andersen")
    c.setTitle(title)
    left,right=32,W-3
    scale=(top-bottom)/limit
    for n in ticks:
        y=bottom+scale*n
        c.setLineWidth(.34)
        c.setStrokeGray(.80)
        c.line(left,y,right,y)
        c.setStrokeGray(0)
        c.setLineWidth(.6)
        c.line(left-2.7,y,left,y)
        label(c,left-5.4,y-2.75,n,8.5,"right")
    c.setLineWidth(.76)
    c.line(left,bottom,left,top)
    c.line(left,bottom,right,bottom)
    label(c,8.15,(bottom+top)/2,ylabel,9.2,angle=90)
    legend(c,height-10.7,key,(left+right)/2)
    return c,left,right,scale

def live_plot(rows,file):
    bottom=17
    c,left,right,scale=frame(file,"Model calls and tools in live attempts without timeouts",
        120,bottom,102,46,range(0,41,10),"Mean time (s)",
        [("dot","Model calls"),("cross","Tool execution")])
    labels=["C1   File edits","C2   Python modules","C3   Project repairs","C4   Web applications"]
    slot=(right-left)/4
    for i,cat in enumerate(LEVELS):
        r,=subset(rows,version="v1",category=cat)
        center=left+slot*(i+.5)
        for off,metric,style in [(-12.0,"mean_model_without_timeout","dot"),
                                 ( 12.0,"mean_tools_without_timeout","cross")]:
            value=r[metric]
            bar(c,center+off-10.25,bottom,20.5,value*scale,style)
            caption=f"{value:.2f}"
            box=stringWidth(caption,FONT,8.15)+3.2
            c.setFillGray(1)
            c.rect(center+off-box/2,bottom+value*scale+1.65,box,8,stroke=0,fill=1)
            label(c,center+off,bottom+value*scale+2.9,caption,8.15)
        label(c,center,4.2,labels[i],9.1)
    c.showPage()
    c.save()

def render(rows, series, path, is_primary, title, limit, ticks, height):
    bottom=28
    c,left,right,scale=frame(path,title,
        height,bottom,height-19,limit,ticks,"Estimated workflow time (s)",
        [(style,name) for v,cat,style,name,count in series])
    slot=(right-left)/len(CORES)
    spacing=17.4 if is_primary else 22
    width=spacing-2.0 if is_primary else 17
    for i,n in enumerate(CORES):
        center=left+(i+0.5)*slot
        label(c,center,bottom-10.8,n,8.5)
        for j,(v,cat,style,name,count) in enumerate(series):
            row,=[r for r in rows if (r['version'],r['category'],int(r['cores']))==(v,cat,n)]
            if int(row['recordings']) != count: raise ValueError("Incorrect denominator")
            value=float(row['workflow'])
            if not 0 < value < limit: raise ValueError("Bar outside plotting range")
            x=center+(j-(len(series)-1)/2)*spacing
            y=bottom+scale*value
            bar(c,x-width/2,bottom,width,scale*value,style)
            txt=f"{value:.2f}"
            size=7.5 if is_primary else 8
            box=stringWidth(txt,FONT,size)+1.2
            c.setFillGray(1)
            c.rect(x-box/2,y+1.4,box,size+.1,stroke=0,fill=1)
            label(c,x,y+2.9,txt,size)
    label(c,(left+right)/2,2.6,"Physical CPU cores",9.2)
    c.showPage()
    c.save()


def draw_bars(live, scaling, out):
    live_plot(live, out/"figure_1_live.pdf")
    data=scaling
    render(data,[
       ("v1","C1","dot","C1   File edits",12),
       ("v1","C2","stripe","C2   Python modules",13),
       ("v1","C3","cross","C3   Project repairs",3)],
       out/"figure_2_workflow.pdf",True,"Estimated workflow latency under the original prompt",93,range(0,81,20),158)
    render(data,[
       ("v3","C4","horiz","V3   Multiple blocks (3 recordings)",3),
       ("v4","C4","vertical","V4   First block only (1 recording)",1)],
       out/"figure_5_web.pdf",False,"C4 follow-ups for the to-do list application",68,range(0,61,10),146)

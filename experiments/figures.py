"""Rebuild the article graphics from the sanitized tables. Pillow 10+, no network.
Uses Segoe UI on Windows or DejaVu Sans elsewhere. Font metrics can differ.
"""
import csv, math
from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

root=Path(__file__).resolve().parents[1]
def table(name):
    with (root/'data'/(name+'.csv')).open(encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))
navy='#102D43'; teal='#006E6A'; blue='#2959A1'; amber='#B74720'; gray='#465F71'
paper='#FCFCF8'; light='#D8E1E2'; fog='#EAF0F3'; mint='#DEF1EC'; peach='#FCEADE'
white='#FFFFFF'; sea='#79E4CB'; gold='#FFB474'
S=2
@lru_cache(None)
def font(n,b):
    win=Path('C:/Windows/Fonts')/('segoeuib.ttf' if b else 'segoeui.ttf')
    return ImageFont.truetype(str(win) if win.exists() else ('DejaVuSans-Bold.ttf' if b else 'DejaVuSans.ttf'),n*S)
def text(x,y,s,n=22,c=navy,b=False,a='lm',w=1150):
    s=str(s)
    while d.textlength(s,font=font(n,b))>w*S:n-=1
    d.text((int(x*S),int(y*S)),s,font=font(n,b),fill=c,anchor=a)
def rect(x,y,X,Y,c,r=0):
    d.rounded_rectangle((x*S,y*S,X*S,Y*S),radius=r*S,fill=c)
def line(x,y,X,Y,c=light,width=2):
    d.line((x*S,y*S,X*S,Y*S),fill=c,width=int(width*S))
def dot(x,y,r,c):
    d.ellipse(((x-r)*S,(y-r)*S,(x+r)*S,(y+r)*S),fill=c)
def poly(coords,c):
    d.polygon([(x*S,y*S) for x,y in coords],fill=c)
def arrow(pts,c=gray):
    for (x,y),(X,Y) in zip(pts,pts[1:]):line(x,y,X,Y,c,3)
    an=math.atan2(Y-y,X-x)
    poly([(X,Y)]+[(X-13*math.cos(an+p),Y-13*math.sin(an+p)) for p in (.48,-.48)],c)
def canvas(h,c=paper):
    global im,d
    im=Image.new('RGB',(1200*S,h*S),c);d=ImageDraw.Draw(im)
def start(k,group,title,sub,h):
    canvas(h)
    rect(0,0,1200,9,teal)
    text(56,52,'FARRZ–PLE    /    '+group.upper(),18,teal,True)
    text(1144,52,'FIG. 0'+str(k)+'    /    03',18,gray,True,'rm')
    text(53,113,title,44,navy,True,w=1090)
    text(56,169,sub,23,gray,w=1090)
    line(56,208,1144,208)
def save(file):
    im.save(root/'figures'/(file+'.png'),optimize=True)
def node(x,y,w,title,sub,c,fill):
    rect(x,y,x+w,y+118,fill,10)
    rect(x,y+16,x+5,y+102,c)
    text(x+19,y+31,title,23,c,True,w=w-32)
    for i,q in enumerate(sub):
        text(x+19,y+67+i*26,q,19,navy,w=w-32)

start(1,'System architecture','Who checks the saved design?',
      'G7 gives the author control of revisions. A second conversation can challenge the evidence.',1034)
text(56,246,'DESIGN HISTORY',17,gray,True)
for i,(x,title,label) in enumerate([(56,'FreeHand 11E','One shell, automatic saves'),(435,'FreeHand 36–49','Source checks and review'),(818,'Native G7','Seven tools and applications')]):
    text(x,287,title,25,navy,True)
    text(x,323,label,21,gray,w=324)
    if i!=2:arrow([(x+306,289),(x+355,289)],teal)
rect(56,367,1144,431,navy,8)
text(75,398,'GOOGLE PLE KIT',18,sea,True)
text(289,398,'Task files, instructions, application services and the model endpoint',22,white,w=815)
arrow([(174,431),(174,474)])
node(56,475,238,'Author',['Investigate, compute,','write a candidate'],blue,'#E5EDFA')
node(341,475,256,'Saved output',['Read files back and','run selected checks'],teal,mint)
node(645,475,241,'Finish gate',['Compare versions','and inspect findings'],teal,mint)
node(935,475,209,'Handoff',['Submit for','external grading'],navy,fog)
for x,X in [(294,340),(597,644),(886,934)]:arrow([(x,535),(X,535)])
arrow([(765,593),(765,689)],blue)
text(782,629,'If selected',19,blue,True)
arrow([(661,594),(661,632),(256,632),(256,596)],teal)
text(455,659,'Repair a failed check',19,teal,True,'mm')
node(599,690,331,'Independent review',['Same model, new context','Up to 3 or 12 investigation turns'],blue,'#E5EDFA')
arrow([(599,747),(175,747),(175,595)],blue)
text(375,716,'Findings return to author',21,blue,True,'mm')
text(375,773,'Recheck after a revision',19,gray,False,'mm')
arrow([(930,746),(1039,746),(1039,595)],teal)
text(1053,653,'Recheck',18,teal,True)
text(1053,679,'version',18,teal,True)
line(56,847,1144,847)
for y,c,label,s in [(887,blue,'Veritas via R2','Author and review loops, tool schemas, image and context limits'),(933,teal,'Local changes','Script and file fingerprints, record readback, focused review option')]:
    rect(57,y-9,75,y+9,c,3)
    text(90,y,label,20,c,True)
    text(292,y,s,21,navy,w=843)
text(56,989,'Both conversations share a workspace. The evaluator grades separately and does not revise the design.',19,gray,w=1090)
save('01-architecture')

curve=table('recovery')
start(2,'Efficiency and scaling','What did another attempt buy?',
      'Recovery replay on 29 tasks. Retry only interruptions, keep completed zeros and count unfinished tasks as zero.',1040)
text(56,246,'MEAN SCORE OVER 29 TASKS',18,gray,True)
for x,label,c in [(770,'Astra',teal),(948,'Sol',blue)]:
    if c==teal:dot(x,246,9,c)
    else:poly([(x,235),(x+11,246),(x,257),(x-11,246)],c)
    text(x+20,245,label,21,c,True)
X=lambda x:142+(x-100)/320*947
Y=lambda y:654-(y-.32)/.24*355
for i in [32,36,40,44,48,52,56]:
    y=Y(i/100);line(142,y,1089,y,light,1)
    text(120,y,f'{i/100:.2f}',19,gray,False,'rm')
for x in range(100,421,40):
    text(X(x),680,x,19,gray,False,'mm')
line(142,654,1089,654,gray,2)
text(615,720,'Cumulative reported tokens across the batch (millions)',21,gray,True,'mm')
for m,c in [('astra',teal),('sol',blue)]:
    seq=[q for q in curve if q['model']==m]
    points=[(X(int(q['recorded_tokens'])/1e6),Y(float(q['score_if_incomplete_zero']))) for q in seq]
    for p,q in zip(points,points[1:]):line(*p,*q,c,4)
    for index,((x,y),r) in enumerate(zip(points,seq),1):
        if m=='astra':dot(x,y,8,c)
        else:poly([(x,y-11),(x+11,y),(x,y+11),(x-11,y)],c)
        if m=='astra' and index==4:continue
        dx,dy={('astra',1):(-46,39),('astra',2):(71,37),('astra',3):(-125,-26),('sol',1):(10,44),('sol',2):(12,-38)}[m,index]
        label=('3–4' if m=='astra' and index==3 else str(index))+'  /  '+format(float(r['score_if_incomplete_zero']),'.3f')
        text(x+dx,y+dy,label,21,c,True,'mm')
text(475,371,'Labels show attempt limit and score',18,gray,False,'mm')
rect(56,760,1144,946,fog,10)
text(79,797,'ASTRA   /   LAST RECOVERY',17,teal,True)
text(79,844,'+7.95M tokens',32,navy,True)
text(79,899,'28 → 29 completions. No score gain.',20,navy,w=445)
line(543,788,543,920,'#C4D2D9')
text(573,797,'SOL   /   ELECTRICAL SPECIFICATIONS',17,blue,True)
runs={x['wave']:int(x['task_tokens']) for x in table('sections') if x['model']=='sol'}
for i,wave in enumerate(sorted(runs)):
    xx=602+i*95
    if i>0:line(xx-95,848,xx,848,blue,3)
    dot(xx,848,7,blue)
    total=sum(v for k,v in runs.items() if k<=wave)
    text(xx,876,f'{total/1e6:.1f}',17,blue,True,'mm')
text(573,914,'Six completed attempts, all zero. Tokens in millions.',19,gray,w=540)
text(56,983,'The chart includes cached input, output and judging. Missing receipts make usage a lower bound.',19,gray,w=1090)
text(56,1011,'The six specification attempts include targeted retries outside the recovery policy.',18,gray,w=1090)
save('02-score-cost')

scores=table('scores')
start(3,'Failure analysis','Where the 27 low scores came from',
      'Two models on the same 29 tasks. Each square represents one first normal completion, grouped by scoring method.',1176)
text(56,247,'BELOW 0.40  /  TOTAL',18,gray,True)
for x,c,l in [(733,amber,'Below 0.40'),(945,'#B8CDD3','0.40 or higher')]:
    rect(x,237,x+19,256,c,3)
    text(x+31,246,l,19,navy)
for x,label,m in [(378,'Astra','astra'),(795,'Sol','sol')]:
    a=next(i for i in scores if i['model']==m and i['group']=='all')
    text(x,301,label+'   '+a['below_040']+' / 29',23,navy,True)
    for ix,(g,l) in enumerate([('program','Program only'),('hybrid','Program + judge'),('rubric','Rubric only')]):
        y=357+ix*55
        row=next(v for v in scores if v['group']==g and v['model']==m)
        if m=='astra':text(57,y,l,22,navy,True)
        text(x-25,y,row['below_040']+' / '+row['n'],20,gray,True,'rm')
        for i in range(int(row['n'])):
            rect(x+i*22,y-10,x+i*22+18,y+10,amber if i<int(row['below_040']) else '#B8CDD3',3)
line(56,517,1144,517)
text(56,561,'ONE DOCUMENTED FINDING PER LOW SCORE',18,gray,True)
text(1144,561,'COUNT',17,gray,True,'rm')
groups={x['category']:int(x['count']) for x in table('failure-groups')}
labels=[('Judge criterion','Missed rubric item'),('Other hard or package condition','Other hard or package condition'),
        ('All-scenario feasibility failed','Infeasible in at least one scenario'),('Registration forfeit','Requirements register penalty'),
        ('Entry-sensitive connectivity','Connectivity sensitive to entry point'),
        ('Text fidelity or length','Insufficient source text or length'),
        ('Mixed. register complete but hard pass rate zero','Complete register, no hard pass (hybrid)')]
for i,(key,label) in enumerate(labels):
    y=614+i*50;v=groups[key]
    text(57,y,label,21,navy,w=475)
    rect(551,y-10,551+v*54,y+10,amber,3)
    text(1117,y,v,23,navy,True,'mm')
rect(56,960,1144,1079,navy,10)
text(82,998,'11 of 23 approvals',27,sea,True)
text(355,998,'were followed by scores below 0.40.',24,white)
text(82,1043,'A review decision describes the draft under review. The score belongs to the final submission.',20,white,w=1038)
text(56,1115,'0.40 is our diagnostic threshold. The groups describe evidence from grading, not unique causes.',19,gray,w=1090)
text(56,1144,'Counts include four withheld tasks in aggregate. Square order does not identify individual tasks.',19,gray,w=1090)
save('03-failures')

# Editorial cover. The diagram is schematic and contains no task imagery.
canvas(675,navy)
for i in range(720,1200,32):line(i,0,i,675,'#1E4056',1)
for j in range(0,675,32):line(720,j,1200,j,'#1E4056',1)
text(60,74,'FARRZ–PLE     /     FROM FREEHAND TO G7',19,sea,True)
for i,s in enumerate(['What','Engineering','Agents Miss']):
    text(55,177+i*95,s,87,white if i<2 else gold,True,w=627)
line(60,460,626,460,'#416077')
text(60,512,'Two models. 29 engineering tasks.',28,white,True)
text(60,565,'27 of 58 results scored below 0.40',24,'#C7DBE4')
text(60,599,'despite passing the agents’ own checks.',24,'#C7DBE4')
for j in range(4):
    y=132+115*j
    for x in range(851,1100,43):
        rect(x,y,x+34,y+57,'#284D63',3)
        for h in (10,22,34,46):line(x+5,y+h,x+29,y+h,'#89AFBA',2)
    line(805,y-18,1102,y-18,sea,6)
    dot(1102,y-18,6,sea)
line(805,114,805,459,sea,7)
for y,c in [(179,sea),(534,gold)]:
    dot(754,y,15,c);dot(754,y,9,navy)
    line(769,y,805,y,c,5)
line(805,534,805,492,gold,4)
dot(805,490,6,gold)
text(843,603,'ONE NETWORK?',19,gold,True)
save('cover')

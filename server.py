import os, json, time, secrets, random, threading, socket, math, sqlite3
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from pathlib import Path
from questions import BANK, MIXED_BANK, CATEGORIES
ROOT=Path(__file__).parent
DB=Path(os.environ.get('GAME_DB',str(ROOT/'games.sqlite3')))
LOCK=threading.RLock()
with sqlite3.connect(DB) as c: c.execute('CREATE TABLE IF NOT EXISTS rooms(code TEXT PRIMARY KEY, data TEXT)')
def load(code):
    with sqlite3.connect(DB) as c:
        row=c.execute('SELECT data FROM rooms WHERE code=?',(code,)).fetchone()
    if not row: raise ValueError('חדר לא נמצא')
    return json.loads(row[0])
def save(r):
    with sqlite3.connect(DB) as c: c.execute('INSERT OR REPLACE INTO rooms VALUES (?,?)',(r['code'],json.dumps(r,ensure_ascii=False)))
def token(): return secrets.token_urlsafe(24)
def player(r,t): return next((p for p in r['players'] if p['token']==t),None)
def rank(r):
    pp=sorted(r['players'],key=lambda p:(-p['score'],-p['exact'],-p['hits'],p['name']))
    out=[]; prev=None; place=0
    for i,p in enumerate(pp):
        key=(p['score'],p['exact'],p['hits'])
        if key!=prev: place=i+1;prev=key
        out.append(dict(id=p['id'],name=p['name'],score=p['score'],rank=place,change=r['baseline'].get(p['id'],place)-place))
    return out
def selected(r):
    return 'mixed' if r.get('bank_version')==2 else 'legacy'
def mixed_categories(count,level):
    # In shorter games rotate the omitted categories; in 3-question games
    # always retain calculation, history and lateral thinking.
    if count==1:return (level%4,)
    if count==2:return ((0,1),(2,3),(0,2),(1,3))[level%4]
    if count==3:return (0,1,2)
    if count==4:return (0,1,2,3)
    return (0,1,2,3,4)
# Final visual estimate: all dimensions come from the same exact numeric answer.
EYE_THEME = 'tree'
def new_eye(r):
    seen=r.setdefault('eye_used',[])
    options=[['angle',n] for n in range(47,138) if n%5] + [['height',n] for n in range(37,88) if n%5]
    fresh=[x for x in options if x not in seen]
    if not fresh:seen.clear();fresh=options
    # Alternate types between games, whenever possible.
    prefer='height' if seen and seen[-1][0]=='angle' else 'angle'
    v=random.choice([x for x in fresh if x[0]==prefer] or fresh)
    seen.append(v)
    return v
def is_eye(r):
    return bool(r.get('eye')) and r['index']==len(r['questions'])-1
def eye_question(r):
    kind,a=r['eye']
    if kind=='angle':
        q='כמה מעלות יש בזווית המסומנת בין שני ענפי העץ?' if EYE_THEME=='tree' else 'כמה מעלות יש בזווית המסומנת בין שני קני החנוכייה?'
        return q,a,'מעלות',f'הזווית בין שני הקווים באיור היא {a} מעלות בדיוק.'
    q='מהו גובה השתיל הקטן באחוזים מגובה השתיל הגדול? השוו בין קצות הגבעולים, המסומנים בקווים.' if EYE_THEME=='tree' else 'מהו גובה גוף הנר הקצר באחוזים מגובה גוף הנר הגבוה? ללא הלהבות.'
    return q,a,'%',f'הגובה הקצר הוא {a}% מהגובה הגבוה, לפי מידות האיור.'
def eye_svg(r):
    kind,a=r['eye'];tree=EYE_THEME=='tree'
    ink='#b8cd88' if tree else '#f6e7ca'
    accent='#efbc73' if tree else '#ffd079'
    # No numeric answer or accessible text containing the solution is sent in the question.
    svg=['<svg viewBox="0 0 360 248" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="איור לשאלת הערכה חזותית">']
    def line(x1,y1,x2,y2,col=ink,w=4):
        svg.append(f'<path d="M{x1:.6f} {y1:.6f}L{x2:.6f} {y2:.6f}" stroke="{col}" stroke-width="{w}" stroke-linecap="round" fill="none"/>')
    if kind=='angle':
        x,y=180,181;rad=127;half=math.radians(a/2)
        dx=rad*math.sin(half);dy=rad*math.cos(half)
        lx,rx=x-dx,x+dx;ty=y-dy
        line(x,y,x,225,ink,7)
        line(x,y,lx,ty,ink,5);line(x,y,rx,ty,ink,5)
        if tree:
            for ex,sign in [(lx,-1),(rx,1)]:
                svg.append(f'<path d="M{ex:.6f} {ty:.6f}q{sign*26} 3 {sign*24} -22q{-sign*25} -1 {-sign*24} 22Z" fill="none" stroke="{ink}" stroke-width="2"/>')
                line(ex,ty,ex+sign*8,ty-8,ink,2)
            line(155,226,205,226,ink,2)
        else:
            line(126,226,234,226,ink,5)
            for ex in (lx,rx):
                line(ex,ty,ex,ty-15,ink,5)
                svg.append(f'<path d="M{ex:.6f} {ty-19:.6f}q-12 -5 0 -21q12 16 0 21Z" fill="{accent}"/>')
        rr=39;ax=rr*math.sin(half);ay=rr*math.cos(half)
        svg.append(f'<path d="M{x-ax:.6f} {y-ay:.6f} A{rr} {rr} 0 0 1 {x+ax:.6f} {y-ay:.6f}" fill="none" stroke="{accent}" stroke-width="5" stroke-linecap="round"/>')
        svg.append(f'<circle cx="{x}" cy="{y}" r="4" fill="{accent}"/>')
    else:
        base=210;full=160
        line(42,base,318,base,ink,2)
        for x,h in [(112,full*a/100),(248,full)]:
            top=base-h
            if tree:
                line(x,base,x,top,ink,5)
                for side,off in [(-1,0.27),(1,0.48),(-1,0.68)]:
                    yy=top+h*off
                    svg.append(f'<path d="M{x} {yy:.6f}q{side*28} 4 {side*31} -19q{-side*24} -7 {-side*31} 19Z" fill="none" stroke="{ink}" stroke-width="2"/>')
                line(x-11,top,x+11,top,accent,3)
                svg.append(f'<path d="M{x-24} 218H{x+24}L{x+18} 240H{x-18}Z" fill="none" stroke="{ink}" stroke-width="2"/>')
            else:
                svg.append(f'<rect x="{x-14}" y="{top:.6f}" width="28" height="{h:.6f}" rx="3" fill="none" stroke="{ink}" stroke-width="3"/>')
                line(x,top,x,top-9,ink,2)
                svg.append(f'<path d="M{x} {top-12:.6f}q-13 -7 0 -24q13 17 0 24Z" fill="{accent}"/>')
            # Unlabelled height brackets, identical baseline.
            bx=x+37
            line(bx,top,bx,base,accent,2)
            line(bx-5,top,bx+5,top,accent,2);line(bx-5,base,bx+5,base,accent,2)
    svg.append('</svg>')
    return ''.join(svg)
def prepare(r,reset=False):
    mixed=selected(r)=='mixed'
    if reset:r['used']=[[] for _ in range(7)]
    r['questions']=[]
    for i in range(7):
        if mixed:
            chosen=[]
            for cat in mixed_categories(r['count'],i):
                available=[j for j in (2*cat,2*cat+1) if j not in r['used'][i]]
                if not available:raise ValueError('אין די שאלות חדשות. אפשר לפתוח חדר חדש.')
                chosen.append(random.choice(available))
            random.shuffle(chosen)
        else:
            available=[j for j in range(len(BANK[i][1])) if j not in r['used'][i]]
            if len(available)<r['count']:raise ValueError('אין די שאלות חדשות. אפשר לפתוח חדר חדש.')
            chosen=random.sample(available,r['count'])
        r['used'][i]+=chosen
        for j in chosen:r['questions'].append([i,j])
    r['eye']=new_eye(r)
    r.update(score_mode='precision',game=secrets.token_hex(8),index=-1,phase='lobby',answers={},drafts={},revisions={},result=[],deadline=0,baseline={},all_answered_at=0,advance_at=0)
    for p in r['players']:p.update(score=0,exact=0,hits=0,category_scores={})
def can_rematch(r):
    if selected(r)=='mixed':
        return all(any(j not in r['used'][i] for j in (2*k,2*k+1)) for i in range(7) for k in mixed_categories(r['count'],i))
    return all(len(BANK[i][1])-len(r['used'][i])>=r['count'] for i in range(7))
def question(r):
    if is_eye(r):return eye_question(r)
    i,j=r['questions'][r['index']]
    return MIXED_BANK[i][j] if selected(r)=='mixed' else BANK[i][1][j]
def category(r):
    if is_eye(r):return 'שאלת עין'
    i,j=r['questions'][r['index']]
    return CATEGORIES[min(j//2,3)] if selected(r)=='mixed' else BANK[i][0]
def advance(r):
    if r['phase']=='reveal' and r['index']+1==len(r['questions']):
        r.update(phase='finished',advance_at=0)
    elif r['phase']=='reveal' and r['count']>1 and (r['index']+1)%r['count']==0:
        r.update(phase='round',advance_at=0)
    elif r['phase'] in ('lobby','reveal','round'):
        if r['phase'] in ('lobby','round') or (r['phase']=='reveal' and r['count']==1):r['baseline']={x['id']:x['rank'] for x in rank(r)}
        r['index']+=1
        r.update(phase='question',answers={},drafts={},revisions={},result=[],deadline=time.time()+r['seconds'],all_answered_at=0,advance_at=0)
    else:raise ValueError('לא ניתן להתקדם עכשיו')
def sync(r):
    now=time.time()
    if r['phase']=='question':
        all_done=bool(r['players']) and len(r['answers'])==len(r['players'])
        if all_done and not r.get('all_answered_at'):
            r['all_answered_at']=now+5
            save(r)
        if not all_done and r.get('all_answered_at'):
            r['all_answered_at']=0
            save(r)
        # allow correction until the earlier of the normal deadline or five-second grace
        if now>=r['deadline'] or (all_done and now>=r.get('all_answered_at',float('inf'))):
            reveal(r);save(r)
    elif r['phase']=='reveal' and r.get('advance_at',0) and now>=r['advance_at']:
        advance(r);save(r)
def sensitivity(answer,unit):
    # A year number is a calendar coordinate, not a physical magnitude.
    if unit in ('לפנה״ס','שנה לספירה'):return 20.0
    if unit=='°C':return max(5.0,abs(answer)*0.2)
    return abs(answer)*0.2 if answer else 1.0
def precision_points(lo,hi,answer,scale):
    if not lo<=answer<=hi:return 0
    width=hi-lo
    if width==0:return 50
    # Half-up rounding, 50 reserved for exact answers.
    return min(49,max(0,math.floor(50/(1+width/scale)+0.5)))
def reveal(r):
    if r['phase']!='question':return
    q,a,u,e=question(r); rows=[]
    effective=dict(r['answers']);effective.update(r.get('drafts',{}))
    widths=sorted(set(x[1]-x[0] for x in effective.values() if x[0]<=a<=x[1] and x[1]>x[0]))
    for p in r['players']:
        ans=effective.get(p['id']);points=0;hit=False
        if ans:
            lo,hi=ans;hit=lo<=a<=hi
            if hit:
                width=hi-lo
                points=precision_points(lo,hi,a,sensitivity(a,u)) if r.get('score_mode')=='precision' else (5 if width==0 else max(1,3-widths.index(width)))
                p['hits']+=1;p['exact']+=int(width==0)
            rows.append(dict(id=p['id'],name=p['name'],lo=lo,hi=hi,hit=hit,points=points))
        p['score']+=points
        cat=category(r); scores=p.setdefault('category_scores',{});scores[cat]=scores.get(cat,0)+points
    r['result']=sorted(rows,key=lambda x:(-x['points'],x['hi']-x['lo'],x['name']));r['phase']='reveal';r['deadline']=0;r['all_answered_at']=0;r['advance_at']=time.time()+12 if r.get('auto',False) else 0
def hall(r):
    awards=[]
    for cat in list(CATEGORIES)+['שאלת עין']:
        best=max((p.get('category_scores',{}).get(cat,0) for p in r['players']),default=0)
        if best:awards.append(dict(category=cat,names=[p['name'] for p in r['players'] if p.get('category_scores',{}).get(cat,0)==best],score=best))
    best=max((p['exact'] for p in r['players']),default=0)
    if best:awards.append(dict(category='צלף הזהב',names=[p['name'] for p in r['players'] if p['exact']==best],score=best))
    return awards
def state(r,t):
    sync(r)
    p=player(r,t); host=t==r['host']; idx=r['index'];phase=r['phase']
    s=dict(scoreMode=r.get('score_mode','legacy'),game=r.get('game','legacy'),code=r['code'],title=r['title'],phase=phase,index=idx,total=len(r['questions']),count=r['count'],seconds=r['seconds'],round=idx//r['count']+1 if idx>=0 else 0,players=len(r['players']),submitted=len(r['answers']),remaining=max(0,math.ceil(r['deadline']-time.time())),host=host,me=p['id'] if p else None,board=rank(r),rematch=can_rematch(r),auto=r.get('auto',False),grace=max(0,math.ceil(min(r.get('all_answered_at') or r['deadline'],r['deadline'])-time.time())) if phase=='question' and r.get('all_answered_at') else 0,advanceIn=max(0,math.ceil(r.get('advance_at',0)-time.time())) if phase=='reveal' else 0)
    if phase=='finished':s['hall']=hall(r)
    if phase=='finished' and host:
        s['availableCounts']=[n for n in (1,2,3,4,5) if can_rematch(dict(r,count=n))]
    if idx>=0:
        q,a,u,e=question(r);s.update(question=q,unit=u,category=category(r),myAnswer=r['answers'].get(p['id']) if p else None,myDraft=r.get('drafts',{}).get(p['id']) if p and phase=='question' else None,myRevision=r.get('revisions',{}).get(p['id'],0) if p else 0)
        if is_eye(r):s['visual']=eye_svg(r)
        if phase in ('reveal','round','finished'):
            s.update(answer=a,explanation=e,result=r['result'])
            if r.get('score_mode')=='precision':s['scoreScale']=sensitivity(a,u)
    return s
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def reply(self,data,status=200):
        b=json.dumps(data,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
    def do_GET(self):
        u=urlparse(self.path)
        if u.path=='/api/state':
            try:
                d=parse_qs(u.query)
                with LOCK:self.reply(state(load(d.get('code',[''])[0]),d.get('token',[''])[0]))
            except ValueError as e:self.reply({'error':str(e)},404)
            return
        if u.path=='/health':self.reply({'ok':True});return
        if u.path not in ('/','/index.html','/play-v2'):self.send_error(404);return
        b=(ROOT/'index.html').read_bytes();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Cache-Control','no-store, no-cache, must-revalidate, max-age=0');self.send_header('Pragma','no-cache');self.send_header('Expires','0');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
    def do_POST(self):
        try:
            n=int(self.headers.get('Content-Length','0'))
            if n<0 or n>16000:raise ValueError('בקשה לא תקינה')
            d=json.loads(self.rfile.read(n));act=urlparse(self.path).path.removeprefix('/api/');t=d.get('token','')
            with LOCK:
                if act=='create':
                    count=int(d.get('count',1));seconds=int(d.get('seconds',30))
                    if count not in (1,2,3,4,5) or seconds not in (20,30,45,60):raise ValueError('הגדרה לא תקינה')
                    while True:
                        code=str(secrets.randbelow(900000)+100000)
                        try:load(code)
                        except ValueError:break
                    t=token();r=dict(code=code,title=str(d.get('title','ט״ו בשבט משפחתי')).strip()[:60] or 'ט״ו בשבט משפחתי',host=t,count=count,seconds=seconds,players=[],bank_version=2,auto=bool(d.get('auto',True)))
                    name=str(d.get('name','')).strip()[:30]
                    if name:r['players'].append(dict(id=secrets.token_hex(8),name=name,token=t,score=0,hits=0,exact=0))
                    prepare(r,True);save(r);self.reply(dict(code=code,token=t));return
                r=load(str(d.get('code','')));p=player(r,t);host=t==r['host']
                sync(r)
                if act=='join':
                    name=str(d.get('name','')).strip()[:30]
                    if not name:raise ValueError('יש להזין שם')
                    if p:self.reply(dict(code=r['code'],token=t));return
                    if any(x['name'].casefold()==name.casefold() for x in r['players']):raise ValueError('השם כבר תפוס, בחרו כינוי אחר')
                    if not host:t=token()
                    r['players'].append(dict(id=secrets.token_hex(8),name=name,token=t,score=0,hits=0,exact=0));save(r);self.reply(dict(code=r['code'],token=t));return
                if act in ('draft','answer'):
                    if not p or r['phase']!='question' or d.get('index')!=r['index'] or d.get('game',r.get('game','legacy'))!=r.get('game','legacy'):raise ValueError('השאלה סגורה')
                    pid=p['id'];rev=int(d.get('rev',0));revisions=r.setdefault('revisions',{})
                    drafts=r.setdefault('drafts',{})
                    if rev and rev<=revisions.get(pid,0):
                        self.reply({'saved':True} if act=='draft' else state(r,t));return
                    if act=='draft' and d.get('clear',False):
                        drafts.pop(pid,None)
                    else:
                        lo,hi=float(d['lo']),float(d['hi'])
                        if not (math.isfinite(lo) and math.isfinite(hi) and 0<=lo<=hi<=1e12):raise ValueError('הטווח אינו תקין')
                        if act=='draft':
                            drafts[pid]=[lo,hi]
                        else:
                            if pid in r['answers'] and not d.get('edit',False):raise ValueError('כבר נשלחה תשובה')
                            r['answers'][pid]=[lo,hi];drafts.pop(pid,None)
                    if rev:revisions[pid]=rev
                    if act=='draft':
                        save(r);self.reply({'saved':True});return
                elif host:
                    if act=='next':
                        if d.get('index',r['index'])!=r['index'] or d.get('phase',r['phase'])!=r['phase']:raise ValueError('המשחק כבר התקדם')
                        if r['phase']=='lobby' and not r['players']:
                            r['players'].append(dict(id=secrets.token_hex(8),name='מנהל המשחק',token=t,score=0,hits=0,exact=0))
                        advance(r)
                    elif act=='reveal':
                        if d.get('index',r['index'])!=r['index']:raise ValueError('המשחק כבר התקדם')
                        reveal(r)
                    elif act=='toggleauto':
                        r['auto']=not r.get('auto',False)
                        if r['phase']=='reveal':r['advance_at']=time.time()+12 if r['auto'] else 0
                    elif act=='extend':
                        if r['phase']!='question':raise ValueError('אין שאלה פתוחה')
                        r['deadline']+=15
                        if r.get('all_answered_at'):r['all_answered_at']=min(r['deadline'],time.time()+15)
                    elif act in ('rematch','reconfigure'):
                        if r['phase']!='finished':raise ValueError('המשחק עדיין פעיל')
                        if act=='reconfigure':
                            count=int(d.get('count',r['count']));seconds=int(d.get('seconds',r['seconds']))
                            if count not in (1,2,3,4,5) or seconds not in (20,30,45,60):raise ValueError('הגדרה לא תקינה')
                            r.update(count=count,seconds=seconds,auto=bool(d.get('auto',r.get('auto',False))),title=str(d.get('title',r['title'])).strip()[:60] or r['title'])
                        reset=not can_rematch(r)
                        if reset and (act!='reconfigure' or not d.get('allowRepeat',False)):raise ValueError('אין מספיק שאלות חדשות. בחרו מספר שאלות אחר או אשרו שימוש חוזר בשאלות.')
                        prepare(r,reset=reset)
                    else:raise ValueError('פעולה לא מוכרת')
                else:raise ValueError('רק מנהל המשחק יכול לבצע פעולה זו')
                save(r);self.reply(state(r,t))
        except (ValueError,KeyError,TypeError,OverflowError) as e:self.reply({'error':str(e) or 'בקשה לא תקינה'},400)
def startup_selftest():
    # Isolated HTTP regression tests; never touches the live game database.
    global DB
    import tempfile, urllib.request, urllib.error
    original=DB
    with tempfile.TemporaryDirectory() as tmp:
        DB=Path(tmp)/'test.sqlite3'
        with sqlite3.connect(DB) as c:c.execute('CREATE TABLE rooms(code TEXT PRIMARY KEY, data TEXT)')
        srv=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
        base='http://127.0.0.1:'+str(srv.server_port)
        def post(act,data,expected=200):
            req=urllib.request.Request(base+'/api/'+act,data=json.dumps(data).encode(),headers={'Content-Type':'application/json'})
            try:
                with urllib.request.urlopen(req,timeout=5) as resp:
                    status=resp.status;out=json.load(resp)
            except urllib.error.HTTPError as exc:
                status=exc.code;out=json.load(exc)
            assert status==expected,(act,status,expected,out)
            return out
        try:
            for path in ('/','/play-v2'):
                with urllib.request.urlopen(base+path,timeout=5) as response:
                    html=response.read().decode('utf-8')
                    assert 'no-store' in response.headers.get('Cache-Control','')
                    assert '<option value="1" selected>1 · 7 שאלות</option>' in html
                    assert 'value="4" selected' not in html
                    assert 'v2.2' in html
            print('SELFTEST OK: actual served HTML, default selection, new entry path, no-cache headers',flush=True)
            for count in range(1,6):
                args=dict(name='Count QA',seconds=30,auto=False)
                if count!=1:args['count']=count
                created=post('create',args)
                with LOCK:
                    room=load(created['code'])
                    assert room['count']==count and len(room['questions'])==7*count
                    assert all(len([q for q in room['questions'] if q[0]==level])==count for level in range(7))
                    room['index']=len(room['questions'])-1
                    assert is_eye(room) and category(room)=='שאלת עין'
                    if count==1:
                        cats=[]
                        for idx in range(len(room['questions'])-1):
                            room['index']=idx;cats.append(category(room))
                        assert set(cats)==set(CATEGORIES) and all(a!=b for a,b in zip(cats,cats[1:]))
                if count==1:
                    t=created['token'];roomcode=created['code']
                    def step(act,**kw):return post(act,dict(code=roomcode,token=t,**kw))
                    state1=step('next',index=-1,phase='lobby')
                    while state1['phase']!='finished':
                        assert state1['phase']!='round', 'single-question games must skip round summary'
                        if state1['phase']=='question':state1=step('reveal',index=state1['index'])
                        else:state1=step('next',index=state1['index'],phase=state1['phase'])
                    assert 1 in state1['availableCounts']
                    state1=step('reconfigure',count=1,seconds=45)
                    assert state1['count']==1 and state1['seconds']==45 and state1['total']==7 and state1['code']==roomcode
            print('SELFTEST OK: default one question, all 1-5 options, category rotation, no redundant round summary and one-question rematch',flush=True)
            for lo,hi,expected in [(100,100,50),(99,101,45),(95,105,33),(90,110,25),(80,120,17),(50,150,8),(0,1000,1),(101,105,0),(99.999,100.001,49),(0,1000000,0)]:
                assert precision_points(lo,hi,100,20)==expected
            assert sensitivity(1948,'שנה לספירה')==20
            assert sensitivity(164,'לפנה״ס')==20
            assert sensitivity(0,'°C')==5
            assert precision_points(0,0,0,5)==50
            assert precision_points(0,5,0,5)==25
            with LOCK:
                fixture=load(created['code'])
                fixture.update(index=0,phase='question',players=[],answers={},drafts={},auto=False)
                answer=question(fixture)[1];unit=question(fixture)[2];scale=sensitivity(answer,unit)
                for i,w in enumerate([0,scale,scale,2*scale]):
                    pid=str(i)
                    fixture['players'].append(dict(id=pid,name=pid,score=0,exact=0,hits=0))
                    fixture['answers'][pid]=[answer,answer+w]
                reveal(fixture)
                assert [p['score'] for p in fixture['players']]==[50,25,25,17]
            print('SELFTEST OK: precision scoring formula, independent equal scores, calendar and zero scales',flush=True)
            h=post('create',dict(name='Host QA',title='QA',count=2,seconds=30,auto=False))
            code=h['code'];host=h['token']
            j=post('join',dict(code=code,name='Player QA'))['token']
            def action(act,t=host,expected=200,**kw):return post(act,dict(code=code,token=t,**kw),expected)
            s=action('next',index=-1,phase='lobby')
            game=s['game']
            with LOCK:
                room=load(code);a=question(room)[1];old=set(map(tuple,room['questions']))
            action('draft',t=j,index=0,game=game,lo=a,hi=a,rev=2)
            action('draft',t=j,index=0,game=game,lo=0,hi=0,rev=1)
            with LOCK:
                room=load(code);p=player(room,j);pid=p['id']
                assert room['drafts'][pid]==[a,a] and not room['answers']
                assert state(room,j)['myDraft']==[a,a] and state(room,host)['myDraft'] is None
            action('answer',index=0,game=game,lo=a,hi=a,rev=3)
            with LOCK:
                room=load(code);assert room['phase']=='question' and len(room['answers'])==1
                room['deadline']=time.time()-1;save(room)
                s=state(room,host)
                assert s['phase']=='reveal' and len(s['result'])==2
                assert all(x['points']==50 for x in s['result'])
            action('draft',t=j,expected=400,index=0,game=game,lo=a,hi=a,rev=4)
            s=action('next',index=0,phase='reveal')
            with LOCK:
                room=load(code);a=question(room)[1]
                assert not room['drafts'] and not room['answers']
            action('answer',t=j,index=1,game=game,lo=a,hi=a,rev=1)
            action('draft',t=j,index=1,game=game,lo=a+1,hi=a+1,rev=2)
            s=action('reveal',index=1)
            assert next(x for x in s['result'] if x['id']==pid)['points']==0
            while s['phase']!='finished':
                if s['phase']=='question':
                    if s['index']==s['total']-1:
                        assert s['category']=='שאלת עין' and '<svg' in s['visual'] and 'answer' not in s
                        with LOCK:
                            room=load(code);eye_answer=question(room)[1];first_eye=room['eye']
                        action('draft',t=j,index=s['index'],game=game,lo=eye_answer,hi=eye_answer,rev=1)
                        s=action('reveal',index=s['index'])
                        assert s['answer']==eye_answer and next(x for x in s['result'] if x['id']==pid)['points']==50
                    else:s=action('reveal',index=s['index'])
                else:s=action('next',index=s['index'],phase=s['phase'])
            assert 3 in s['availableCounts']
            action('reconfigure',t=j,expected=400,count=3,seconds=45)
            s=action('reconfigure',count=3,seconds=45,title='New QA',auto=True)
            assert s['phase']=='lobby' and s['game']!=game and s['code']==code
            assert s['count']==3 and s['seconds']==45 and s['players']==2 and s['auto']
            assert all(x['score']==0 for x in s['board'])
            with LOCK:
                room=load(code);assert old.isdisjoint(set(map(tuple,room['questions'])))
                assert player(room,j)['id']==pid
                assert room['eye']!=first_eye and room['eye'][0]!=first_eye[0]
                assert len(room['questions'])==len(room['used'])*3
            s=action('next',index=-1,phase='lobby')
            action('draft',t=j,expected=400,index=0,game=game,lo=1,hi=1,rev=999)
            print('SELFTEST OK: draft expiry scoring, revision ordering, locked edit, same-room reconfigure, new questions, stale game rejection, final eye question and unique rematch',flush=True)
        finally:
            srv.shutdown();srv.server_close();thread.join(timeout=2);DB=original
if __name__=='__main__':
    startup_selftest()
    port=int(os.environ.get('PORT','8000'))
    print(f'Serving on {port}',flush=True)
    ThreadingHTTPServer(('0.0.0.0',port),Handler).serve_forever()

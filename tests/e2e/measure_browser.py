"""How fast the web app feels, against the private Luma of run.sh: one JSON line per measure (docs/performance.md).

    tests/e2e/run.sh --measure

N: runs per measure. LOOPS: times a title is opened and closed for the memory check. IDLE: seconds left alone."""
import json,os,re,statistics as st,time
from playwright.sync_api import sync_playwright
BASE=os.environ['LUMA_E2E_BASE_URL']; N=int(os.environ.get('N','7')); LOOPS=int(os.environ.get('LOOPS','60')); IDLE=int(os.environ.get('IDLE','90'))
VP={'desktop':{'width':1440,'height':900},'phone':{'width':390,'height':844}}
FR='''()=>{window.__f=[];let p=performance.now();const t=n=>{window.__f.push(n-p);p=n;window.__r=requestAnimationFrame(t)};window.__r=requestAnimationFrame(t)}'''
FS='''()=>{cancelAnimationFrame(window.__r);return window.__f.slice(1)}'''
out=lambda vp,k,v: print(json.dumps({'view':vp,'measure':k,**v}),flush=True)
def summ(x): x=sorted(x); return {'median_ms':round(st.median(x)),'p90_ms':round(x[min(len(x)-1,int(.9*len(x)))]),'n':len(x)}
def ready(pg):
    pg.get_by_role('button',name='Search',exact=True).first.wait_for(); pg.wait_for_function("!document.documentElement.hasAttribute('data-splash')")
def ctx_(b,vp,sw='allow'):
    c=b.new_context(viewport=VP[vp],is_mobile=vp=='phone',has_touch=vp=='phone',service_workers=sw); c.route('**/api/hero/content*',lambda r:r.fulfill(json={'movies':[]})); c.route('**/api/home',lambda r:r.fulfill(json={'rails':[]})); pg=c.new_page()
    assert pg.request.post(BASE+'/api/auth/login',data={'name':'qa','pin':'1234'}).ok; return c,pg
def opensearch(pg): pg.get_by_role('button',name='Search',exact=True).first.click(); pg.locator('input[type=search]:visible').first.wait_for()
with sync_playwright() as p:
    b=p.chromium.launch(args=['--no-proxy-server','--enable-precise-memory-info'])
    for vp in VP:
        cold=[];warm=[];fcp=[];net=[]
        for _ in range(N):
            c,pg=ctx_(b,vp); cd=c.new_cdp_session(pg); cd.send('Network.enable'); z=[0]; cd.on('Network.loadingFinished',lambda e:z.__setitem__(0,z[0]+e['encodedDataLength']))
            t=time.perf_counter(); pg.goto(BASE+'/'); ready(pg); cold.append((time.perf_counter()-t)*1e3); net.append(z[0]/1e3)
            fcp.append(pg.evaluate("performance.getEntriesByName('first-contentful-paint')[0]?.startTime||0"))
            pg.wait_for_timeout(1500); t=time.perf_counter(); pg.reload(); ready(pg); warm.append((time.perf_counter()-t)*1e3); c.close()
        out(vp,'page_cold_to_ready',summ(cold)); out(vp,'page_warm_to_ready',summ(warm)); out(vp,'first_contentful_paint',summ(fcp)); out(vp,'transferred_until_ready_kb',{'median':round(st.median(net))})
        c,pg=ctx_(b,vp,'block'); errs=[]; pg.on('pageerror',lambda e:errs.append(str(e))); pg.goto(BASE+'/'); ready(pg); pg.wait_for_timeout(5000)
        S=[];K=[];M={'Interstellar':[],'Breaking Bad':[]};F=[];X=[]
        for i in range(N):
            for q,t_ in (('Interstel','Interstellar'),('Breaking','Breaking Bad')):
                pg.goto(BASE+'/'); ready(pg); pg.wait_for_timeout(700)
                t=time.perf_counter(); opensearch(pg); X.append((time.perf_counter()-t)*1e3)
                pg.locator('input[type=search]:visible').first.fill(q); t=time.perf_counter(); r=pg.get_by_text(t_,exact=True).first; r.wait_for(); S.append((time.perf_counter()-t)*1e3)
                pg.wait_for_timeout(400); pg.evaluate(FR); t=time.perf_counter(); r.click(); pg.locator('[data-owned-watch]').first.wait_for(state='attached'); M[t_].append((time.perf_counter()-t)*1e3)
                pg.wait_for_timeout(700); F+=pg.evaluate(FS)
        out(vp,'search_open',summ(X)); out(vp,'search_type_to_result',summ(S)); out(vp,'movie_detail_open',summ(M['Interstellar'])); out(vp,'tv_detail_open',summ(M['Breaking Bad']))
        out(vp,'frames_while_opening',{'frames':len(F),'over_25ms_pct':round(100*sum(f>25 for f in F)/len(F),1),'over_50ms':sum(f>50 for f in F),'worst_ms':round(max(F))})
        nav=[]
        for i in range(N):
            pg.goto(BASE+'/'); ready(pg); pg.wait_for_timeout(800 if i else 5000)
            pg.get_by_role('button',name='Account',exact=True).first.click(); t=time.perf_counter(); pg.get_by_text('Settings',exact=True).first.click(); pg.get_by_text('Connectors',exact=True).first.wait_for(); nav.append((time.perf_counter()-t)*1e3)
        out(vp,'navigate_to_settings',summ(nav))
        # kiosk: one page left open; open and go back LOOPS times, then sit idle
        pg.goto(BASE+'/'); ready(pg); cd=c.new_cdp_session(pg); cd.send('Performance.enable')
        def mem():
            for _ in range(3): cd.send('HeapProfiler.collectGarbage')
            m={x['name']:x['value'] for x in cd.send('Performance.getMetrics')['metrics']}; return {'heap_mb':round(m['JSHeapUsedSize']/1e6,2),'nodes':int(m['Nodes']),'listeners':int(m['JSEventListeners'])}
        def once(q,t_):
            opensearch(pg); pg.locator('input[type=search]:visible').first.fill(q); pg.get_by_text(t_,exact=True).first.click(); pg.locator('[data-owned-watch]').first.wait_for(state='attached'); pg.wait_for_timeout(150)
            if vp=='phone':
                pg.go_back(); pg.wait_for_timeout(350); pg.get_by_role('button',name='Close',exact=True).first.click()
            else:
                for _ in range(4):
                    pg.keyboard.press('Escape'); pg.wait_for_timeout(250)
                    if not pg.locator('[data-owned-watch]').count() and not pg.locator('input[type=search]:visible').count(): break
            pg.wait_for_timeout(350)
            assert not pg.locator('[data-owned-watch]').count(),'detail did not close'
        try:
            for i in range(5): once('Interstel','Interstellar'); once('Breaking','Breaking Bad')
            out(vp,'memory_after_10_opens',mem())
            for i in range(LOOPS//2): once('Interstel','Interstellar'); once('Breaking','Breaking Bad')
            out(vp,f'memory_after_{10+LOOPS//2*2}_opens',mem())
        except Exception as e: out(vp,'memory_loop_failed',{'why':str(e)[:200]}); pg.goto(BASE+'/'); ready(pg)
        R=[]; pg.on('request',lambda r:R.append(re.sub(r'\?.*','',r.url.replace(BASE,'')))); a=mem(); cd.send('Performance.getMetrics'); m0={x['name']:x['value'] for x in cd.send('Performance.getMetrics')['metrics']}; pg.wait_for_timeout(IDLE*1000); m1={x['name']:x['value'] for x in cd.send('Performance.getMetrics')['metrics']}
        out(vp,f'home_idle_{IDLE}s',{'requests':{u:R.count(u) for u in set(R)},'main_thread_busy_pct':round(100*(m1['TaskDuration']-m0['TaskDuration'])/IDLE,2),'before':a,'after':mem()})
        if errs: out(vp,'page_errors',{'errors':errs[:3]})
        c.close()
    b.close()

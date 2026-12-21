"""Optional offline browser acceptance over saved unified researcher reports."""
import argparse,json
from pathlib import Path
from playwright.sync_api import sync_playwright
p=argparse.ArgumentParser();p.add_argument('--inputs',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
assert ('data','backtest') in tuple(zip(a.output.resolve().parts,a.output.resolve().parts[1:])), 'evidence must be under data/backtest'
a.output.mkdir(parents=True,exist_ok=False);inputs=json.loads(a.inputs.read_text());results=[]
with sync_playwright() as playwright:
 browser=playwright.chromium.launch(headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
 context=browser.new_context(locale='zh-CN');context.route('http://**/*',lambda r:r.abort());context.route('https://**/*',lambda r:r.abort())
 for key,path in inputs['reports'].items():
  for width in (1280,1024,390):
   page=context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)));page.set_viewport_size({'width':width,'height':1000})
   page.goto(Path(path).as_uri(),wait_until='load');assert page.locator('h1').inner_text()
   assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'),(key,width,'initial overflow')
   if key.startswith('stress-'):
    assert page.locator('script.allocation-record').count()==105
    assert page.locator('#allocation-decisions tbody tr').count()==25
    for i in range(4):page.locator('#allocation-next').click()
    assert page.locator('#allocation-decisions tbody tr').count()==5
    page.locator('#allocation-decisions tbody tr button').last.click()
    assert '01:44:00' in page.locator('#allocation-selected h3').first.inner_text()
    assert page.locator('#allocation-next-decision').is_disabled()
    page.locator('#allocation-search').fill('rare-symbol-final');assert page.locator('#allocation-decisions tbody tr').count()==1
    page.locator('#allocation-search').fill('absent-symbol');assert page.locator('#allocation-decisions tbody tr').count()==0
    page.locator('#allocation-search').fill('');assert page.locator('#allocation-decisions tbody tr').count()==25
   if key.startswith(('event-','final-event-')):
    if key.startswith('final-event-'):assert page.locator('#confirmation-summary').is_visible()
    page.locator('[data-report-target="allocation"]').click();url=page.url
    assert page.locator('#allocation-workspace').is_visible()
    total=page.locator('script.allocation-record').count();assert total>0
    assert page.locator('#allocation-decisions tbody tr').count()==min(25,total)
    first=page.locator('#allocation-selected h3').first.inner_text()
    if total>1:
     page.locator('#allocation-next-decision').click();assert page.locator('#allocation-selected h3').first.inner_text()!=first
     page.locator('#allocation-prev-decision').click();assert page.locator('#allocation-selected h3').first.inner_text()==first
    assert page.url==url
    page.locator('#allocation-search').fill('nonexistent-symbol');assert page.locator('#allocation-decisions tbody tr').count()==0
    page.locator('#allocation-search').fill('BTCUSDT');assert page.locator('#allocation-decisions tbody tr').count()>0
    page.locator('#allocation-search').fill('');page.locator('[data-allocation-sort="beta"]').click()
    page.locator('#allocation-decisions tbody tr button').last.click()
    page.locator('#allocation-selected details summary').click()
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'),(key,width,'detail overflow')
    assert page.locator('[data-report-view="allocation"] a[href*=".html"]').count()==0
    page.screenshot(path=str(a.output/f'{key}-{width}-allocation.png'))
    for target in ('strategy','details','analysis'):
     page.locator(f'[data-report-target="{target}"]').click();assert page.locator(f'[data-report-view="{target}"]').is_visible()
    page.locator('[data-chart-action="end"]').click();page.locator('[data-chart-action="start"]').click()
   if key.startswith('comparison-'):
    assert page.locator('#trials tbody tr').count()==6
    for group in ('risk','cost','increment','performance'):
     page.locator(f'[data-metric-view="{group}"]').click();assert page.locator('#trials tbody tr').count()==6
     assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'),(key,width,group,'overflow')
     page.screenshot(path=str(a.output/f'{key}-{width}-{group}.png'))
    page.locator('#q').fill('absent-candidate');assert page.locator('#trials tbody tr').count()==0
    page.locator('#q').fill('');page.locator('#phase').select_option('validation');assert page.locator('#trials tbody tr').count()==3
    page.locator('#allocation').select_option('risk_only');assert page.locator('#trials tbody tr').count()==1
    href=page.locator('#trials tbody tr a').get_attribute('href');assert (Path(path).parent/href).is_file()
    page.locator('#allocation').select_option('');page.locator('#phase').select_option('')
    page.locator('[data-column="net_return"]').click()
    vals=page.locator('#trials tbody tr').evaluate_all('(rs)=>rs.map(r=>Number(r.cells[3].title))');assert vals==sorted(vals)
    page.locator('[data-column="net_return"]').click()
    vals=page.locator('#trials tbody tr').evaluate_all('(rs)=>rs.map(r=>Number(r.cells[3].title))');assert vals==sorted(vals,reverse=True)
   if key.startswith('review-'):page.locator('details summary').last.click()
   assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'),(key,width,'final overflow')
   assert not errors,(key,width,errors)
   page.screenshot(path=str(a.output/f'{key}-{width}.png'))
   results.append({'name':key,'width':width,'status':'passed'});print(json.dumps(results[-1]),flush=True);page.close()
 (a.output/'results.json').write_text(json.dumps({'chromium':browser.version,'checks':results},indent=2)+'\n')
 print(json.dumps({'chromium':browser.version,'passed':len(results)}));browser.close()

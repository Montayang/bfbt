/* Exercise only the repository's fixed report script. No browser/network assets. */
function verifyQuickReport(script) {
  function assert(ok, msg) { if (!ok) throw new Error(msg); }
  class Element {
    constructor() { this.children=[];this.listeners={};this.dataset={};this.value='';this.textContent='';this.attributes={}; }
    appendChild(x) { this.children.push(x); }
    replaceChildren() { this.children=[]; }
    addEventListener(k,f) { this.listeners[k]=f; }
    setAttribute(k,v) { this.attributes[k]=v; }
    fire(k,extra={}) { this.listeners[k]({preventDefault(){},...extra}); }
  }
  const elements=Object.fromEntries(['qr-data','results','q','period','interval','factor','horizon','page-size','result-count','page-number','previous','next','download'].map(k=>[k,new Element()]));
  const rows=[
    {id:'negative',period:'A',interval:'15m',factor:'F1',horizon:'1d',mean_rank_ic:-.1},
    {id:'positive',period:'B',interval:'1h',factor:'F2',horizon:'6h',mean_rank_ic:.3},
    {id:'missing',period:'A',interval:'15m',factor:'F1',horizon:null,mean_rank_ic:null},
    {id:'zero',period:'A',interval:'15m',factor:'F2',horizon:'1d',mean_rank_ic:0},
    {id:'precise-low',period:'A',interval:'15m',factor:'F1',horizon:'1d',mean_rank_ic:.10000001},
    {id:'precise-high',period:'A',interval:'15m',factor:'F1',horizon:'1d',mean_rank_ic:.10000002},
  ];
  for(const r of rows)r.search=Object.values(r).filter(x=>x!==null).join(' ').toLowerCase();
  const columns=['factor','period','role','interval','horizon','mean_rank_ic'];
  elements['qr-data'].textContent=JSON.stringify({rows,columns,numeric:['mean_rank_ic'],percent:[],text:{unavailable:'Unavailable',status:'Showing',of:'of',total:'total'}});
  elements['page-size'].value='2';
  const headers=columns.map(k=>{const e=new Element();e.dataset.key=k;return e;});
  const tbody=new Element();elements.results.tBodies=[tbody];elements.results.tHead={rows:[{cells:headers}]};
  const document={getElementById:k=>elements[k],createElement:()=>new Element()};
  new Function('document',script)(document);
  const ids=()=>tbody.children.map(r=>r.dataset.id);
  assert(ids().join()==='negative,positive','first page');
  elements.next.fire('click');assert(ids().join()==='missing,zero','next page');
  headers[5].fire('click');assert(ids().join()==='negative,zero','numeric ascending, zero genuine');
  elements.next.fire('click');assert(ids().join()==='precise-low,precise-high','raw precision');
  elements.next.fire('click');assert(ids().join()==='positive,missing','missing last ascending');
  headers[5].fire('keydown',{key:'Enter'});assert(ids().join()==='positive,precise-high','keyboard descending reset');
  elements.next.fire('click');elements.next.fire('click');assert(ids().join()==='negative,missing','missing last descending');
  for(const [key,value] of [['period','A'],['interval','15m'],['factor','F1'],['horizon','1d']]){elements[key].value=JSON.stringify(value);elements[key].fire('change');}
  assert(elements['result-count'].textContent.includes('3 of 6'),'all four filters');
  elements.q.value='PRECISE A';elements.q.fire('input');assert(ids().join()==='precise-high,precise-low','case independent AND keywords');
  elements.q.value='';elements.q.fire('input');
  elements.horizon.value='null';elements.horizon.fire('change');assert(ids().join()==='missing','missing horizon filter');
  assert(tbody.children[0].children.at(-1).textContent==='Unavailable','missing is not zero');
  for(const key of ['period','interval','factor','horizon'])elements[key].value='';
  elements.q.value='positive';elements.q.fire('input');assert(ids().join()==='positive','search reaches all pages');
  elements.q.value='nothing';elements.q.fire('input');assert(ids().length===0&&elements.next.disabled,'empty filtered page');
  return 'quick-report-dom: passed (paging, filters, search, raw numeric ordering, missing-last, keyboard)';
}
if(typeof module!=='undefined' && typeof require!=='undefined' && require.main===module){
  const input=JSON.parse(require('fs').readFileSync(0,'utf8'));console.log(verifyQuickReport(input.script));
}

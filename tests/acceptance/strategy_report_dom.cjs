/* Executes the production comparison script without a browser or network. */
function verifyStrategyReport(script) {
  function assert(ok,message){if(!ok)throw new Error(message);}
  class Element {
    constructor(){this.children=[];this.dataset={};this.value='';this.textContent='';this.attributes={};}
    append(...e){this.children.push(...e);}
    replaceChildren(){this.children=[];}
    setAttribute(k,v){this.attributes[k]=v;}
    fire(k){this['on'+k]();}
    set innerHTML(v){throw new Error('Unsafe innerHTML mutation');}
  }
  const ids=['experiment-data','q','phase','status','template','allocation','count','trials','page-size','page-number','previous','next','metric-note'];
  const elements=Object.fromEntries(ids.map(k=>[k,new Element()]));elements['page-size'].value='100';
  const rows=[
    {candidate:'small',candidate_id:'small',allocation_label:'small',phase:'development',status:'succeeded',template:'conditional_fixed',net_return:.1,strategy:{entry:{threshold:.2}}},
    {candidate:'large',candidate_id:'large',allocation_label:'large',phase:'validation',status:'succeeded',template:'conditional_fixed',net_return:.9,strategy:{entry:{threshold:.1}}},
    {candidate:'missing',candidate_id:'missing',allocation_label:'missing',phase:'validation',status:'failed',template:'conditional_trailing',net_return:null,strategy:{entry:{threshold:.2}}}
  ];
  const columns=['candidate','phase','status','net_return'];
  const parameter=new Element();parameter.dataset.parameter='entry.threshold';
  const tbody=new Element(),head=new Element();elements.trials.tBodies=[tbody];elements.trials.tHead={rows:[head]};
  elements['experiment-data'].textContent=JSON.stringify({rows,groups:{performance:columns},numeric:['net_return'],percent:[],text:{unavailable:'Unavailable'}});
  const document={getElementById:k=>elements[k],createElement:()=>new Element(),querySelectorAll:s=>s==='[data-parameter]'?[parameter]:[]};
  new Function('document',script)(document);
  const shown=()=>tbody.children.map(r=>r.children[0].children[0].textContent).join();
  const sort=()=>head.children[3].children[0].fire('click');
  assert(shown()==='small,large,missing','initial full candidate table');
  sort();assert(shown()==='small,large,missing','ascending, unavailable last');
  sort();assert(shown()==='large,small,missing','raw numeric descending, unavailable last');
  elements.phase.value='validation';elements.phase.fire('change');assert(shown()==='large,missing','phase filter');
  parameter.value='0.1000';parameter.fire('change');assert(shown()==='large','parameter numeric equivalence');
  parameter.value='';elements.template.value='conditional_trailing';elements.template.fire('change');assert(shown()==='missing','template filter');
  assert(tbody.children[0].children[3].textContent==='Unavailable','unavailable is not zero');
  elements.template.value='';elements.q.value='not-found';elements.q.fire('input');assert(shown()==='','empty search');
  elements.q.value='';elements.q.fire('input');elements.phase.value='';elements.phase.fire('change');elements['page-size'].value='1';elements['page-size'].fire('change');
  assert(tbody.children.length===1&&!elements.next.disabled,'paging');elements.next.fire('click');assert(shown()==='small','page retains numeric order');
  return 'strategy-report-dom: passed (filters, numeric sort, missing-last, parameter equivalence, paging, safe text)';
}
if(typeof module!=='undefined' && typeof require!=='undefined' && require.main===module){
  const input=JSON.parse(require('fs').readFileSync(0,'utf8'));console.log(verifyStrategyReport(input.script));
}

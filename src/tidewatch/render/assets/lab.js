(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const data = JSON.parse($("lab-data").textContent);
  const form = $("lab-form"), fields = form.elements;
  const mobile = matchMedia("(max-width:620px)");
  const extra = form.querySelector(".lab-more");
  function layout(){extra.open=!mobile.matches}
  mobile.addEventListener("change",layout);
  layout();
  const dates = data.coverage.map(x => x.date);
  const fmt = x => x == null ? "—" : (x>0?"+":"")+(100*x).toFixed(2)+"%";
  const tone = x => x>0?"pos":x<0?"neg":"";
  const signed = x => '<b class="'+tone(x)+'">'+fmt(x)+'</b>';
  const escape = x => String(x??"—").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;");
  const mean = (rows,key) => rows.length ? rows.reduce((s,r)=>s+Number(r[key]),0)/rows.length : null;
  const valid = rows => rows.filter(r=>r.status==="ok");
  const days = rows => new Set(rows.map(r=>r.date)).size;
  const diff = (a,b) => a==null||b==null?null:a-b;
  const pp = x => x==null?"—":fmt(x).replace("%"," 个百分点");
  const quantile = (rows,p) => {
    if(!rows.length)return null;
    const a=rows.map(r=>r.gap).sort((x,y)=>x-y),i=(a.length-1)*p;
    return a[Math.floor(i)]+(i%1)*(a[Math.ceil(i)]-a[Math.floor(i)]);
  };
  function table(id,head,rows){
    $(id).innerHTML='<table><thead><tr>'+head.map(x=>'<th>'+x+'</th>').join("")+
      '</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(v=>'<td>'+(v??"—")+'</td>').join("")+'</tr>').join("")+'</tbody></table>';
  }
  const labels={ok:"已评价",pending:"待更新",missing:"缺行情",no_pool:"缺次日池",conflict:"价格或板序待核"};
  const libraryKey="tw-lab-close-v1";
  let config, hits, detail, page, result;
  $("lab-version").textContent="探索性研究 · 日线至 "+data.through+" · "+data.version.slice(0,8);
  table("days",["交易日","涨停","炸板","跌停","有首封","次日可评价","有次二日开盘","范围外"],
    [...data.coverage].reverse().map(x=>[escape(x.date),x.up,x.failed,x.down,x.first,x.measured,x.t2,x.excluded]));
  $("gaps").textContent=Object.entries(labels).map(([k,v])=>v+" "+data.rows.filter(x=>x.status===k).length).join(" · ");
  if(data.missingDays?.length)$("gaps").textContent+="　缺少收盘池 "+data.missingDays.join("、");
  for(const r of data.rows.filter(x=>!["pending","ok"].includes(x.status))){
    const note=document.createElement("p");
    note.textContent=[r.date,r.code,r.name,labels[r.status]].join(" · ");
    $("coverage").append(note);
  }
  function view(id){
    document.querySelectorAll(".tw-lab [data-view]").forEach(b=>{
      b.setAttribute("aria-pressed",String(id===b.dataset.view));
      $(b.dataset.view).hidden=id!==b.dataset.view;
    });
    if(id==="library")library();
  }
  document.querySelectorAll(".tw-lab [data-view]").forEach(b=>b.onclick=()=>view(b.dataset.view));
  const early = r => r.first < "10:00";
  function matrix(rows){
    const board=config.axis==="board", single=config.axis==="only";
    const axes=board?["首板","二板","三板","四板及以上"]:["10:00 前","10:00 起"];
    const cols=board?["不足 50 家","至少 50 家"]:single?["全部环境"]:["低于 70%","至少 70%"];
    const cells=[];
    $("grid-title").textContent=fields.axis.selectedOptions[0].text;
    table("matrix",[board?"板序":"首封",...cols],axes.map((a,i)=>[a,...cols.map((_,j)=>{
      const group=rows.filter(r=>(board?Math.min(r.board,4)-1:Number(!early(r)))===i &&
        (board?Number(r.count>=50):single?0:Number(r.rate>=.7))===j);
      const v=valid(group), key=cells.push(group)-1;
      return '<button data-cell="'+key+'" '+(group.length?"":"disabled")+'>'+signed(mean(v,"gap"))+
        '<span>'+v.length+' / '+group.length+' 条 · '+days(v)+' 日</span></button>';
    })]));
    const g=cells.map(c=>mean(valid(c),"gap"));
    $("contrast").textContent=board?"二板减首板 · "+cols.map((col,j)=>col+" "+pp(diff(g[j+2],g[j]))).join("　"):
      single?"早封减晚封　"+pp(diff(g[0],g[1])):"交互差（高封板率早晚差 − 低封板率早晚差）　"+pp(diff(diff(g[1],g[3]),diff(g[0],g[2])));
    $("matrix").querySelectorAll("button").forEach(b=>b.onclick=()=>{
      const n=Number(b.dataset.cell);
      select(cells[n],axes[Math.floor(n/cols.length)]+" · "+cols[n%cols.length]);
    });
  }
  function select(rows,title){
    detail=[...rows].sort((a,b)=>b.date.localeCompare(a.date)||a.code.localeCompare(b.code));
    page=0;
    $("detail-title").textContent=title+" · "+detail.length;
    paginate();
  }
  function paginate(){
    const total=Math.max(1,Math.ceil(detail.length/10));
    $("prev").disabled=page===0;
    $("next").disabled=page>=total-1;
    $("position").textContent=(page+1)+" / "+total;
    table("detail",["日期","证券","板序","首封","炸板","开盘溢价","收盘变化","最低变化","T+2 开盘","晋级","状态"],
      detail.slice(page*10,page*10+10).map(r=>[escape(r.date),escape(r.name)+" "+escape(r.code),r.board,
        escape(r.first),r.breaks,signed(r.gap),signed(r.change),signed(r.low),signed(r.t2),
        r.promoted==null?"—":r.promoted?"是":"否",labels[r.status]]));
  }
  $("prev").onclick=()=>{page--;paginate()};
  $("next").onclick=()=>{page++;paginate()};
  $("all").onclick=()=>select(hits,"全部命中");
  function run(){
    const c=Object.fromEntries(new FormData(form));
    if(c.start>c.end || (c.minTurn && c.maxTurn && +c.minTurn>+c.maxTurn)){
      $("notice").textContent="请检查起止日期及换手率范围";$("output").hidden=true;return;
    }
    config=c;
    const base=data.rows.filter(r=>r.date>=c.start&&r.date<=c.end&&(!c.board||Math.min(r.board,4)===+c.board));
    const common=base.filter(r=>((!c.early&&c.axis==="board")||r.first)&&
      ((!c.rate&&c.axis!=="time")||r.rate!=null)&&(!c.breaks||r.breaks!=null)&&
      (!c.down||r.down!=null)&&(!(c.minTurn||c.maxTurn)||r.turnover!=null));
    hits=common.filter(r=>(!c.early||Number(early(r))===+c.early)&&(!c.rate||100*r.rate>=+c.rate)&&
      (!c.up||r.count>=+c.up)&&(!c.down||r.down<=+c.down)&&(!c.breaks||r.breaks<=+c.breaks)&&
      (!c.minTurn||r.turnover>=+c.minTurn)&&(!c.maxTurn||r.turnover<=+c.maxTurn));
    const included=new Set(hits), control=common.filter(r=>!included.has(r)), v=valid(hits);
    result={n:v.length,days:days(v),mean:mean(v,"gap"),promotion:mean(v,"promoted")};
    $("notice").textContent="基础 "+base.length+" → 共同覆盖 "+common.length+" → 命中 "+hits.length+" → 可评价 "+v.length+
      "　"+(!common.length?"无共同覆盖":!hits.length?"没有符合条件的记录":!v.length?"暂无可评价结果":
        result.days<30||v.length<100?"小样本，仅作描述":"探索性统计");
    $("output").hidden=false;
    $("metrics").innerHTML=[["开盘溢价",signed(result.mean)],["收盘变化",signed(mean(v,"change"))],
      ["晋级率",result.promotion==null?"—":(result.promotion*100).toFixed(1)+"%"],
      ["开盘 P05",signed(quantile(v,.05))],["交易日",result.days],["证券数",new Set(v.map(x=>x.code)).size]]
      .map(([k,x])=>"<div><span>"+k+"</span><strong>"+x+"</strong></div>").join("");
    table("compare",["分组","可评价 / 总量","开盘均值","中位数","胜率","晋级率","最低变化均值"],
      [["基础样本",base],["共同覆盖",common],["命中",hits],["未命中",control]].map(([k,a])=>{
        const b=valid(a);
        return [k,b.length+" / "+a.length,signed(mean(b,"gap")),signed(quantile(b,.5)),
          b.length?(100*b.filter(r=>r.gap>0).length/b.length).toFixed(1)+"%":"—",
          b.length?(100*mean(b,"promoted")).toFixed(1)+"%":"—",signed(mean(b,"low"))];
      }));
    matrix(hits);
    select(hits,"全部命中");
  }
  form.onsubmit=e=>{e.preventDefault();run()};
  form.oninput=()=>{$("output").hidden=true;$("notice").textContent="配置已变更，请重新运行"};
  function reset(){
    form.reset();
    for(const name of ["start","end"]){
      const f=fields.namedItem(name);
      f.min=dates[0];f.max=dates.at(-1);f.value=name==="start"?f.min:f.max;
    }
    run();
  }
  $("clear").onclick=reset;
  const experiment=()=>({snapshot:data.version,config,result,created:new Date().toISOString()});
  function saved(){return JSON.parse(localStorage.getItem(libraryKey)||"[]")}
  $("save").onclick=()=>{
    try{localStorage.setItem(libraryKey,JSON.stringify([experiment(),...saved()]));view("library")}
    catch{$("notice").textContent="浏览器未能保存，请导出配置 JSON"}
  };
  function library(){
    const area=$("saved");area.textContent="";
    const records=saved();
    if(!records.length)area.textContent="暂无实验。运行条件收益分析后可保存。";
    for(const r of records){
      const article=document.createElement("article"), b=document.createElement("button");
      article.textContent=[new Date(r.created).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai"}),r.config.start+" 至 "+r.config.end,
        r.result.n+" 条",fmt(r.result.mean),r.snapshot===data.version?"同一快照":"历史快照"].join(" · ")+"　";
      b.textContent="复用条件";
      b.onclick=()=>{
        Object.entries(r.config).forEach(([k,x])=>{const f=fields.namedItem(k);if(f)f.value=x});
        view("study");form.requestSubmit();
      };
      article.append(b);area.append(article);
    }
  }
  function download(name,content){
    const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([content]));
    a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  }
  $("config").onclick=()=>download("experiment.json",JSON.stringify(experiment(),null,2));
  $("csv").onclick=()=>{
    const keys=["date","code","name","board","first","breaks","turnover","count","rate","down","gap","change","low","promoted","t2","status"];
    const quote=x=>'"'+(typeof x==="string"&&/^\s*[=+@-]/.test(x)?"'":"")+String(x??"").replaceAll('"','""')+'"';
    download("samples.csv","\ufeff"+[keys.join(","),...detail.map(r=>keys.map(k=>quote(r[k])).join(","))].join("\r\n"));
  };
  reset();
})();

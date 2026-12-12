(async function () {
  const poster = document.querySelector("#poster");
  const fit = () => { poster.style.zoom = String(Math.min(1, window.innerWidth / 1080)); };
  fit();
  window.addEventListener("resize", fit);
  await document.fonts.ready;
  const host = document.querySelector("#chart");
  if (host) {
    const rows = JSON.parse(document.querySelector("#chart-data").textContent);
    const colors = getComputedStyle(poster);
    const tone = (name) => colors.getPropertyValue(name).trim();
    const chart = echarts.init(host, null, {renderer:"svg", width:host.clientWidth, height:host.clientHeight});
    chart.setOption({
      animation:false,
      textStyle:{fontFamily:colors.fontFamily},
      aria:{enabled:true},
      grid:{left:14,right:20,top:14,bottom:28},
      xAxis:{type:"category",data:rows.map(r=>r[0]),axisTick:{show:false},
        axisLabel:{color:tone("--muted"),interval:0,fontSize:13,width:145,overflow:"truncate"},
        axisLine:{lineStyle:{color:tone("--line")}}},
      yAxis:{type:"value",show:false},
      series:[{type:"bar",barMaxWidth:105,data:rows.map(r=>({value:r[1],
        itemStyle:{color:tone(r[1]<0?"--green":"--red")}}))}]
    });
  }
  document.documentElement.dataset.ready = "true";
})();

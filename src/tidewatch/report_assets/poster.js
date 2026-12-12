(async function () {
  const poster = document.querySelector("#poster");
  if (new URLSearchParams(location.search).get("studio-preview") === "1") {
    poster.classList.add("studio-preview");
  }
  const fit = () => { poster.style.zoom = String(Math.min(1, window.innerWidth / 1080)); };
  fit();
  window.addEventListener("resize", fit);
  await document.fonts.ready;
  const host = document.querySelector("#chart");
  if (host) {
    const rows = JSON.parse(document.querySelector("#chart-data").textContent);
    const colors = getComputedStyle(poster);
    const tone = (name) => colors.getPropertyValue(name).trim();
    const reportKey = poster.dataset.reportKey;
    const labelValue = (value) => {
      if (reportKey === "hot-themes") return (value > 0 ? "+" : "") + value.toFixed(2) + "%";
      if (reportKey === "seat-flows") {
        if (Math.abs(value) < 0.005) return "0.00";
        return (value > 0 ? "+" : "") + value.toFixed(2);
      }
      const display = reportKey === "market-mood" ? Math.abs(value) : value;
      return String(Math.round(display));
    };
    const chart = echarts.init(host, null, {renderer:"svg", width:host.clientWidth, height:host.clientHeight});
    chart.setOption({
      animation:false,
      textStyle:{fontFamily:colors.fontFamily},
      aria:{enabled:true},
      grid:{left:14,right:20,top:28,bottom:28},
      xAxis:{type:"category",data:rows.map(r=>r[0]),axisTick:{show:false},
        axisLabel:{color:tone("--muted"),interval:0,fontSize:13,width:145,overflow:"truncate"},
        axisLine:{lineStyle:{color:tone("--line")}}},
      yAxis:{type:"value",show:false},
      series:[{type:"bar",barMaxWidth:105,barMinHeight:6,
        label:{show:true,position:"top",distance:4,color:tone("--ink"),fontFamily:colors.fontFamily,
          fontSize:13,fontWeight:700,formatter:params=>labelValue(Number(params.value))},
        data:rows.map(r=>({value:r[1],label:{position:r[1]<0?"bottom":"top"},
          itemStyle:{color:tone(r[1]<0?"--green":"--red"),
            borderRadius:r[1]<0?[0,0,4,4]:[4,4,0,0]}}))}]
    });
  }
  document.documentElement.dataset.ready = "true";
})();

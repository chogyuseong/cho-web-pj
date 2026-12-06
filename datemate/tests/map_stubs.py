"""지도 화면 테스트가 함께 쓰는 가짜 네이버 지도 SDK 와 Leaflet 지도 붙잡기.

예전에는 팝업 지도 테스트(test_popup_map_ui.py)에 있었다. 팝업스토어 기능을 지우면서(2026-12-06) 여기로 옮겼다."""

NAVER_STUB = """()=>{
  window.__naverMarkers=[];window.__naverListeners=[];window.__fits=0;window.__opened=[];
  function LatLng(lat,lng){this.lat=()=>lat;this.lng=()=>lng;}
  window.naver={maps:{LatLng,Point:function(x,y){this.x=x;this.y=y;},LatLngBounds:function(){this.extend=()=>{};this.hasLatLng=()=>true;},
    Map:function(){this.fitBounds=()=>{window.__fits++;};this.destroy=()=>{};},
    Marker:function(options){this.options=options;this.setMap=map=>{this.removed=!map;};window.__naverMarkers.push(this);},
    Polyline:function(){},Circle:function(){},
    InfoWindow:function(options){this.content=options.content;this.open=()=>{this.isOpen=true;window.__opened.push(this.content);};this.close=()=>{this.isOpen=false;};},
    Event:{addListener:(target,name,fn)=>{const l={target,name,fn,removed:false};window.__naverListeners.push(l);return l;},removeListener:l=>{l.removed=true;}}}};
  statusData.map_js_key='stub-key';
}"""
NAVER_ACTIVE = "window.__naverMarkers.filter(m=>!m.removed&&m.options.icon.content.includes({kind}))"
FESTIVALS = NAVER_ACTIVE.format(kind='"festival-marker"')

LEAFLET_CAPTURE = """async()=>{await loadLeaflet();statusData.map_js_key=null;window.courseMaps=[];const create=L.map;
  L.map=function(...args){const map=create(...args);window.courseMaps.push(map);return map;};}"""

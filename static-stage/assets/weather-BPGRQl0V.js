import{a as e}from"./index-CFsw7-zk.js";const s={getCurrentWeather:async()=>{const{data:t}=await e.get("/api/v1/weather/current",{silent:!0});return t},getNextDayForecast:async(t=!1)=>{const{data:a}=await e.get(`/api/v1/weather/forecast${t?"?refresh=true":""}`,{silent:!0});return a}};export{s as w};
//# sourceMappingURL=weather-BPGRQl0V.js.map

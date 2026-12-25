"use client";

import { useEffect, useRef } from "react";
import L from "leaflet";
import { bizStepLabel, fmtTime } from "@/lib/format";

export type JourneyStop = {
  lat?: number | string | null;
  lon?: number | string | null;
  where_gln?: string | null;
  where_name?: string | null;
  biz_step?: string | null;
  event_time_utc?: string | null;
};

export default function JourneyMap({ journey, height = 320 }: { journey: JourneyStop[]; height?: number }) {
  const divRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layerRef = useRef<L.LayerGroup | null>(null);

  useEffect(() => {
    if (!divRef.current) return;
    if (!mapRef.current) {
      const map = L.map(divRef.current, { scrollWheelZoom: false }).setView([16.047, 107.206], 5);
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
      }).addTo(map);
      mapRef.current = map;
      layerRef.current = L.layerGroup().addTo(map);
    }
    const map = mapRef.current!;
    const layer = layerRef.current!;
    layer.clearLayers();
    const pts: [number, number][] = [];
    const seen: Record<string, boolean> = {};
    for (const s of journey || []) {
      if (s.lat === null || s.lat === undefined || s.lon === null || s.lon === undefined) continue;
      const lat = Number(s.lat);
      const lon = Number(s.lon);
      if (Number.isNaN(lat) || Number.isNaN(lon)) continue;
      const key = s.where_gln || `${lat},${lon}`;
      if (seen[key]) continue;
      seen[key] = true;
      pts.push([lat, lon]);
      const icon = L.divIcon({
        className: "",
        html: '<span style="display:block;width:14px;height:14px;border-radius:50%;background:#2f4b8f;border:2px solid #fff;box-shadow:0 0 0 2px #2f4b8f"></span>',
        iconSize: [14, 14],
        iconAnchor: [7, 7],
      });
      L.marker([lat, lon], { icon })
        .addTo(layer)
        .bindPopup(
          `<b>${s.where_name || s.where_gln || "Cơ sở"}</b><br>` +
          `${bizStepLabel(s.biz_step)} · ${fmtTime(s.event_time_utc)}`
        );
    }
    if (pts.length > 1) {
      L.polyline(pts, { color: "#2f4b8f", weight: 3, opacity: 0.8 }).addTo(layer);
    }
    if (pts.length) map.fitBounds(pts, { padding: [28, 28], maxZoom: 8 });
    const t = setTimeout(() => map.invalidateSize(), 120);
    return () => clearTimeout(t);
  }, [journey]);

  useEffect(() => {
    return () => {
      if (mapRef.current) {
        mapRef.current.remove();
        mapRef.current = null;
        layerRef.current = null;
      }
    };
  }, []);

  return <div ref={divRef} style={{ height, borderRadius: 12, border: "1.5px solid var(--line)", background: "#eef0f6" }} aria-label="Bản đồ hành trình" />;
}

/** Small adapter for the pinned Leaflet browser distribution. */
import { assignmentStatus } from "./mapModel";
import type { MapItem, MapRoute, Point } from "./mapModel";

interface Layer {
  addTo(target: LeafletMap | LayerGroup): this;
  remove(): this;
  on(event: string, listener: () => void): this;
  bindTooltip(content: HTMLElement): this;
}
interface LayerGroup extends Layer { clearLayers(): this }
interface LeafletMap {
  remove(): void;
  fitBounds(bounds: Point[], options?: { padding: Point; maxZoom: number }): void;
  setView(point: Point, zoom: number): this;
  panTo(point: Point): this;
}
export interface Leaflet {
  map(host: HTMLElement, options: object): LeafletMap;
  tileLayer(url: string, options: object): Layer;
  layerGroup(): LayerGroup;
  divIcon(options: object): unknown;
  marker(point: Point, options: object): Layer;
  polyline(points: Point[], options: object): Layer;
}

export async function loadLeaflet() {
  const [{ default: leaflet }] = await Promise.all([
    import("leaflet"),
    import("leaflet/dist/leaflet.css"),
  ]);
  return leaflet;
}

function text(label: string) {
  const element = document.createElement("span");
  element.textContent = label;
  return element;
}

export function createLeafletMap(
  leaflet: Leaflet,
  host: HTMLElement,
  callbacks: { onTileError: () => void; onSelect: (key: string) => void },
) {
  const map = leaflet.map(host, { attributionControl: false, scrollWheelZoom: false, preferCanvas: true })
    .setView([28.6139, 77.209], 11);
  const overlay = leaflet.layerGroup().addTo(map);
  let basemap: Layer | undefined;

  return {
    setBasemapVisible(visible: boolean) {
      if (!visible) {
        const layer = basemap;
        basemap = undefined;
        layer?.remove();
      } else if (!basemap) {
        const layer = leaflet.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19 });
        basemap = layer;
        layer.on("tileerror", () => {
          if (basemap === layer) callbacks.onTileError();
        }).addTo(map);
      }
    },
    render(markers: MapItem[], routes: MapRoute[], selection: string) {
      overlay.clearLayers();
      for (const route of routes) {
        if (route.points.length < 2) continue;
        const vehicle = route.data.route.vehicle_id;
        const selected = selection === "route:" + vehicle;
        leaflet.polyline(route.points, {
          color: assignmentStatus(route.data) === "route_paused" ? "#d35466" : "#1b9d8e",
          weight: selected ? 6 : 4, dashArray: route.usesRoadGeometry ? undefined : "7 6",
        }).bindTooltip(text(vehicle + (route.usesRoadGeometry ? " · OSRM road shape" : " · stop connections"))).on("click", () => callbacks.onSelect("route:" + vehicle))
          .addTo(overlay);
        if (selected) for (const { point, sequence, name } of route.stops) {
          const index = text(String(sequence));
          leaflet.marker(point, {
            icon: leaflet.divIcon({ className: "map-stop-icon", iconSize: [22, 22], html: index }),
            title: "Stop " + sequence + " · " + name,
            interactive: false, keyboard: false,
          }).addTo(overlay);
        }
      }
      for (const marker of markers) {
        const icon = leaflet.divIcon({
          className: "map-marker " + marker.kind + " " + (marker.urgency ?? "") +
            " " + (marker.fulfillment ?? "") +
            (selection === marker.key ? " selected" : ""),
          iconSize: [22, 22],
          html: text(({ shelter: "S", warehouse: "W", volunteer: "V" })[marker.kind]),
        });
        leaflet.marker(marker.point, { icon, title: marker.name, alt: marker.name, keyboard: true,
          zIndexOffset: marker.kind === "volunteer" ? 200 : 0 })
          .bindTooltip(text(marker.name + " · " + marker.detail))
          .on("click", () => callbacks.onSelect(marker.key)).addTo(overlay);
      }
    },
    fit(points: Point[]) {
      if (points.length) map.fitBounds(points, { padding: [35, 35], maxZoom: 15 });
    },
    focus(point: Point) { map.panTo(point); },
    dispose() {
      basemap = undefined;
      map.remove();
    },
  };
}

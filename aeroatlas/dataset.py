"""Flight Atlas 列式数据 -> 可查询索引。

原始 flights.json 中 airports / routes 都是并行数组（见源仓库 app.js 的 unpack）。
这里在内存中展开为对象并建立机场、国家、城市、航司、航线索引，供 API 使用。
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

_WS_RE = re.compile(r"[\s_\-]+")


def _norm(value) -> str:
    return _WS_RE.sub(" ", str(value or "")).strip().lower()


def haversine(lat1, lon1, lat2, lon2) -> float:
    radius = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


class Place:
    """查询端点：机场 / 城市 / 国家，内部统一为机场下标集合。"""

    __slots__ = ("kind", "key", "label", "airports")

    def __init__(self, kind: str, key: str, label: str, airports):
        self.kind = kind
        self.key = key
        self.label = label
        self.airports = set(airports)

    def json(self) -> dict:
        return {
            "type": self.kind,
            "key": self.key,
            "label": self.label,
            "airport_count": len(self.airports),
        }


class FlightDataset:
    def __init__(self, raw: dict, others: dict | None = None, data_sha256: str | None = None):
        self.raw = raw
        self.others_raw = others or {}
        self.data_sha256 = data_sha256
        self.built = raw.get("built")
        self.routes_as_of = raw.get("routes_as_of")
        self.countries = dict(raw.get("countries", {}))
        self.sources = {int(s.get("id", -1)): s for s in raw.get("sources", [])}
        self.airlines = list(raw.get("airlines", []))
        self._country_name_index = {_norm(name): code for code, name in self.countries.items()}

        self.airports: list[dict] = []
        self.code_index: dict[str, int] = {}
        self.name_index: dict[str, set[int]] = defaultdict(set)
        self.country_airports: dict[str, set[int]] = defaultdict(set)

        self.routes: list[dict] = []
        self.airport_routes: list[list[int]] = []
        self.airline_routes: dict[int, list[int]] = defaultdict(list)
        self.country_routes: dict[str, set[int]] = defaultdict(set)
        self.country_pair_routes: dict[tuple[str, str], set[int]] = defaultdict(set)

        self.airline_index: dict[str, list[int]] = defaultdict(list)
        self.cities: list[dict] = []
        self.city_index: dict[str, list[int]] = defaultdict(list)
        self.others: list[dict] = []
        self.other_code_index: dict[str, int] = {}

        self._build_airports()
        self._build_routes()
        self._build_airlines()
        self._build_cities()
        self._build_others()

    # ---------- 索引构建 ----------
    def _build_airports(self) -> None:
        a = self.raw["airports"]
        n = len(a["code"])
        towns = a.get("town") or [""] * n
        wikis = a.get("wiki") or [""] * n
        for i in range(n):
            cc = a["country"][i]
            airport = {
                "index": i,
                "code": a["code"][i],
                "name": a["name"][i],
                "city": a["city"][i] or "",
                "town": towns[i] or "",
                "country_code": cc,
                "country": self.countries.get(cc, cc),
                "lat": a["lat"][i],
                "lon": a["lon"][i],
                "wiki": None if wikis[i] == "-" else (wikis[i] or None),
                "route_count": 0,
                "passengers_per_year": 0,
            }
            self.airports.append(airport)
            self.code_index[airport["code"].upper()] = i
            for text in (airport["code"], airport["name"], airport["city"], airport["town"]):
                if text:
                    self.name_index[_norm(text)].add(i)
            self.country_airports[cc].add(i)
        self.airport_routes = [[] for _ in range(n)]

    def _build_routes(self) -> None:
        r = self.raw["routes"]
        n = len(r["a"])
        seasonal = r.get("s") or [0] * n
        months = r.get("n") or [0] * n
        years = r.get("y") or [0] * n
        fw = r.get("fw") or [0] * n
        fm = r.get("fm") or [0] * n
        fs = r.get("fs") or [0] * n
        ff = r.get("ff") or [0] * n
        fsrc = r.get("fsrc") or [0] * n
        ta = r.get("ta") or [0] * n
        tb = r.get("tb") or [0] * n
        for i in range(n):
            ai, bi = r["a"][i], r["b"][i]
            ab, ba = int(r["ab"][i]), int(r["ba"][i])
            ap_a, ap_b = self.airports[ai], self.airports[bi]
            airline_ids = [int(k) for k in (r["al"][i] or [])]
            route = {
                "id": i,
                "from": ap_a,
                "to": ap_b,
                "passengers_ab": ab,
                "passengers_ba": ba,
                "passengers_per_year": ab + ba,
                "distance_km": round(haversine(ap_a["lat"], ap_a["lon"], ap_b["lat"], ap_b["lon"])),
                "airline_ids": airline_ids,
                "source_ids": [int(r["src"][i])],
                "seasonal": bool(seasonal[i]),
                "months": int(months[i]),
                "year": int(years[i]),
                "frequency": {
                    "per_week": round(fw[i] / 10, 1),
                    "months": int(fm[i]),
                    "seats_per_flight": int(fs[i]),
                    "load_factor": round(ff[i] / 100, 2) if ff[i] else 0,
                    "source_id": int(fsrc[i]),
                }
                if fw[i]
                else None,
                "minutes": {"ab": int(ta[i]), "ba": int(tb[i])},
            }
            self.routes.append(route)
            self.airport_routes[ai].append(i)
            self.airport_routes[bi].append(i)
            ap_a["route_count"] += 1
            ap_b["route_count"] += 1
            ap_a["passengers_per_year"] += ab + ba
            ap_b["passengers_per_year"] += ab + ba
            cc_a, cc_b = ap_a["country_code"], ap_b["country_code"]
            self.country_routes[cc_a].add(i)
            self.country_routes[cc_b].add(i)
            self.country_pair_routes[(cc_a, cc_b)].add(i)
            self.country_pair_routes[(cc_b, cc_a)].add(i)
            for k in airline_ids:
                self.airline_routes[k].append(i)

    def _build_airlines(self) -> None:
        for k, name in enumerate(self.airlines):
            self.airline_index[_norm(name)].append(k)

    def _build_cities(self) -> None:
        for k, city in enumerate(self.raw.get("cities", [])):
            idxs = [i for i in city.get("airports", []) if 0 <= i < len(self.airports)]
            entry = {
                "index": k,
                "name": city["name"],
                "country_code": city.get("cc", ""),
                "country": self.countries.get(city.get("cc", ""), city.get("cc", "")),
                "airports": idxs,
            }
            self.cities.append(entry)
            self.city_index[_norm(city["name"])].append(k)

    def _build_others(self) -> None:
        o = self.others_raw
        for i, code in enumerate(o.get("code", [])):
            cc = o.get("country", [""] * len(o.get("code", [])))[i]
            entry = {
                "code": code,
                "name": o.get("name", [""] * len(o.get("code", [])))[i],
                "city": o.get("city", [""] * len(o.get("code", [])))[i],
                "country_code": cc,
                "country": self.countries.get(cc, cc),
                "has_scheduled_routes": False,
            }
            self.others.append(entry)
            self.other_code_index[code.upper()] = i

    # ---------- 解析查询端点 ----------
    def resolve_country(self, value) -> str | None:
        if value is None or value == "":
            return None
        text = str(value).strip()
        upper = text.upper()
        if upper in self.countries:
            return upper
        return self._country_name_index.get(_norm(text))

    def resolve_airline(self, value) -> int | None:
        if value is None or value == "":
            return None
        if isinstance(value, int) or str(value).strip().isdigit():
            k = int(value)
            return k if 0 <= k < len(self.airlines) else None
        ids = self.airline_index.get(_norm(value))
        return ids[0] if ids else None

    def resolve_place(self, value, hint: str | None = None) -> Place | None:
        if value is None or str(value).strip() == "":
            return None
        text = str(value).strip()
        upper = text.upper()
        norm = _norm(text)
        hint = (hint or "").lower()

        if hint in ("country", "nation"):
            cc = self.resolve_country(text)
            return Place("country", cc or text, self.countries.get(cc, text), self.country_airports.get(cc, set())) if cc else None
        if hint in ("airport", "iata", "code"):
            idx = self.code_index.get(upper)
            if idx is None and norm in self.name_index:
                idx = sorted(self.name_index[norm])[0]
            return Place("airport", self.airports[idx]["code"], self.airports[idx]["name"], {idx}) if idx is not None else None
        if hint in ("city", "metropolitan"):
            keys = self.city_index.get(norm, [])
            if keys:
                airports = set()
                for k in keys:
                    airports.update(self.cities[k]["airports"])
                return Place("city", self.cities[keys[0]]["name"], self.cities[keys[0]]["name"], airports)
            return None

        # 自动识别：2 位国家码 / 3 位 IATA / 城市 / 机场名 / 国家名 / 模糊匹配
        if len(upper) == 2 and upper in self.countries:
            return Place("country", upper, self.countries[upper], self.country_airports.get(upper, set()))
        if len(upper) == 3 and upper in self.code_index:
            ap = self.airports[self.code_index[upper]]
            return Place("airport", ap["code"], ap["name"], {ap["index"]})
        if norm in self.city_index:
            k = self.city_index[norm][0]
            city = self.cities[k]
            return Place("city", city["name"], city["name"], city["airports"])
        if norm in self.name_index:
            idxs = sorted(self.name_index[norm])
            ap = self.airports[idxs[0]]
            return Place("airport", ap["code"] if len(idxs) == 1 else norm, ap["name"] if len(idxs) == 1 else f"{len(idxs)} 个机场", idxs)
        cc = self._country_name_index.get(norm)
        if cc:
            return Place("country", cc, self.countries[cc], self.country_airports.get(cc, set()))
        candidates = [
            i for i, ap in enumerate(self.airports)
            if norm in _norm(" ".join((ap["code"], ap["name"], ap["city"], ap["town"])))
        ][:20]
        if candidates:
            return Place("airport", norm, norm, candidates)
        return None

    def _place_routes(self, place: Place | None) -> set[int]:
        if not place:
            return set()
        result: set[int] = set()
        for i in place.airports:
            result.update(self.airport_routes[i])
        return result

    # ---------- 序列化 ----------
    def _airport_json(self, ap: dict) -> dict:
        return {
            "code": ap["code"],
            "name": ap["name"],
            "city": ap["city"],
            "town": ap["town"],
            "country_code": ap["country_code"],
            "country": ap["country"],
            "lat": ap["lat"],
            "lon": ap["lon"],
            "route_count": ap["route_count"],
            "passengers_per_year": ap["passengers_per_year"],
            "wiki": ("https://en.wikipedia.org/wiki/" + ap["wiki"].replace(" ", "_")) if ap.get("wiki") else None,
        }

    def _route_json(self, i: int) -> dict:
        r = self.routes[i]
        source_names = []
        for sid in r["source_ids"]:
            source = self.sources.get(sid)
            if source:
                source_names.append(source.get("short") or source.get("name"))
        return {
            "id": r["id"],
            "from": self._airport_json(r["from"]),
            "to": self._airport_json(r["to"]),
            "passengers_per_year": r["passengers_per_year"],
            "passengers_ab": r["passengers_ab"],
            "passengers_ba": r["passengers_ba"],
            "distance_km": r["distance_km"],
            "flight_time_minutes": r["minutes"],
            "airlines": [
                {"id": k, "name": self.airlines[k]}
                for k in r["airline_ids"] if 0 <= k < len(self.airlines)
            ],
            "sources": source_names,
            "frequency": r["frequency"],
            "seasonal": r["seasonal"],
            "months": r["months"],
            "year": r["year"],
        }

    # ---------- 查询接口 ----------
    def meta(self) -> dict:
        return {
            "built": self.built,
            "routes_as_of": self.routes_as_of,
            "upstream": "https://github.com/tjaffee99/flights#flight-atlas",
            "about": self.raw.get("about"),
            "data_sha256": self.data_sha256,
            "counts": {
                "airports_with_routes": len(self.airports),
                "airports_without_routes": len(self.others),
                "routes": len(self.routes),
                "airlines": len(self.airlines),
                "countries": len(self.countries),
                "cities": len(self.cities),
            },
            "sources": list(self.sources.values()),
        }

    def search_airports(self, q=None, country=None, city=None, limit=50, offset=0, include_others=False) -> dict:
        cc = self.resolve_country(country) if country else None
        items = []
        for ap in self.airports:
            if cc and ap["country_code"] != cc:
                continue
            if city and _norm(city) not in _norm(ap["city"] + " " + ap["town"]):
                continue
            if q and _norm(q) not in _norm(" ".join((ap["code"], ap["name"], ap["city"], ap["town"]))):
                continue
            items.append(self._airport_json(ap))
        if include_others:
            for ap in self.others:
                if cc and ap["country_code"] != cc:
                    continue
                if city and _norm(city) not in _norm(ap["city"]):
                    continue
                if q and _norm(q) not in _norm(" ".join((ap["code"], ap["name"], ap["city"]))):
                    continue
                items.append(ap)
        items.sort(key=lambda x: (-x.get("route_count", 0), x.get("code", "")))
        return {"total": len(items), "offset": offset, "limit": limit, "airports": items[offset:offset + limit]}

    def search_airlines(self, q=None, limit=50, offset=0) -> dict:
        items = []
        for k, name in enumerate(self.airlines):
            if q and _norm(q) not in _norm(name):
                continue
            routes = self.airline_routes.get(k, [])
            airports = set()
            for i in routes:
                airports.add(self.routes[i]["from"]["index"])
                airports.add(self.routes[i]["to"]["index"])
            items.append({
                "id": k,
                "name": name,
                "route_count": len(routes),
                "airport_count": len(airports),
                "top_routes": [
                    {"id": i, "from": self.routes[i]["from"]["code"], "to": self.routes[i]["to"]["code"],
                     "passengers_per_year": self.routes[i]["passengers_per_year"]}
                    for i in sorted(routes, key=lambda x: -self.routes[x]["passengers_per_year"])[:5]
                ],
            })
        items.sort(key=lambda x: (-x["route_count"], x["name"]))
        return {"total": len(items), "offset": offset, "limit": limit, "airlines": items[offset:offset + limit]}

    def airline_detail(self, name_or_id) -> dict | None:
        k = self.resolve_airline(name_or_id)
        if k is None:
            return None
        routes = self.airline_routes.get(k, [])
        airports = set()
        countries = set()
        for i in routes:
            r = self.routes[i]
            airports.update((r["from"]["index"], r["to"]["index"]))
            countries.update((r["from"]["country_code"], r["to"]["country_code"]))
        top = sorted(routes, key=lambda x: -self.routes[x]["passengers_per_year"])[:20]
        wikis = self.raw.get("airline_wiki") or []
        logos = self.raw.get("airline_logo") or []
        wiki = wikis[k] if k < len(wikis) and wikis[k] not in ("-", "") else None
        return {
            "id": k,
            "name": self.airlines[k],
            "route_count": len(routes),
            "airport_count": len(airports),
            "country_count": len(countries),
            "countries": sorted(countries),
            "wiki": ("https://en.wikipedia.org/wiki/" + wiki.replace(" ", "_")) if wiki else None,
            "logo": logos[k] if k < len(logos) else None,
            "top_routes": [self._route_json(i) for i in top],
        }

    def list_countries(self, q=None, limit=300) -> dict:
        items = []
        for cc, name in self.countries.items():
            if q and _norm(q) not in _norm(cc + " " + name):
                continue
            items.append({
                "code": cc,
                "name": name,
                "airport_count": len(self.country_airports.get(cc, set())),
                "route_count": len(self.country_routes.get(cc, set())),
            })
        items.sort(key=lambda x: (-x["route_count"], x["code"]))
        return {"total": len(items), "limit": limit, "countries": items[:limit]}

    def list_cities(self, q=None, limit=100) -> dict:
        items = []
        for city in self.cities:
            if q and _norm(q) not in _norm(city["name"] + " " + city["country_code"]):
                continue
            items.append({
                "name": city["name"],
                "country_code": city["country_code"],
                "country": city["country"],
                "airports": [self.airports[i]["code"] for i in city["airports"]],
            })
        items.sort(key=lambda x: x["name"])
        return {"total": len(items), "limit": limit, "cities": items[:limit]}

    def airport_detail(self, code_or_name) -> dict | None:
        place = self.resolve_place(code_or_name, "airport")
        if not place or len(place.airports) != 1:
            return None
        ap = self.airports[next(iter(place.airports))]
        data = self._airport_json(ap)
        routes = sorted(self.airport_routes[ap["index"]], key=lambda x: -self.routes[x]["passengers_per_year"])
        data["top_routes"] = [self._route_json(i) for i in routes[:20]]
        data["airlines"] = sorted(
            {self.airlines[k] for i in routes for k in self.routes[i]["airline_ids"] if 0 <= k < len(self.airlines)}
        )
        return data

    def _connections(self, from_place: Place, to_place: Place, limit: int) -> list[dict]:
        src, dst = from_place.airports, to_place.airports
        seen = set()
        result = []
        for a in src:
            for ri in self.airport_routes[a]:
                r = self.routes[ri]
                other = r["to"]["index"] if r["from"]["index"] == a else r["from"]["index"]
                if other in src or other in dst:
                    continue
                for rj in self.airport_routes[other]:
                    s = self.routes[rj]
                    end = s["to"]["index"] if s["from"]["index"] == other else s["from"]["index"]
                    if end not in dst:
                        continue
                    key = (a, other, end)
                    if key in seen:
                        continue
                    seen.add(key)
                    via = self.airports[other]
                    result.append({
                        "from": self.airports[a]["code"],
                        "via": via["code"],
                        "to": self.airports[end]["code"],
                        "distance_km": r["distance_km"] + s["distance_km"],
                        "passengers_per_year": min(r["passengers_per_year"], s["passengers_per_year"]),
                        "legs": [self._route_json(ri), self._route_json(rj)],
                    })
        result.sort(key=lambda x: (-x["passengers_per_year"], x["distance_km"]))
        return result[:limit]

    def query_routes(self, params: dict) -> dict:
        """主查询：机场/城市/国家之间、航司网络，可任意组合过滤。"""
        from_place = self.resolve_place(params.get("from"), params.get("from_type"))
        to_place = self.resolve_place(params.get("to"), params.get("to_type"))
        warnings = []
        if params.get("from") and not from_place:
            warnings.append(f"无法识别起点: {params['from']}")
        if params.get("to") and not to_place:
            warnings.append(f"无法识别终点: {params['to']}")

        airline_raw = params.get("airline")
        airline_id = None
        if params.get("airline_id"):
            airline_id = self.resolve_airline(params["airline_id"])
            if airline_id is None:
                warnings.append(f"无法识别航司 ID: {params['airline_id']}")
        elif airline_raw:
            airline_id = self.resolve_airline(airline_raw)
            if airline_id is None:
                warnings.append(f"无法识别航司: {airline_raw}")

        cc_from = self.resolve_country(params.get("country_from")) if params.get("country_from") else None
        cc_to = self.resolve_country(params.get("country_to")) if params.get("country_to") else None
        if params.get("country_from") and not cc_from:
            warnings.append(f"无法识别起点国家: {params['country_from']}")
        if params.get("country_to") and not cc_to:
            warnings.append(f"无法识别终点国家: {params['country_to']}")

        if airline_id is not None:
            candidate = set(self.airline_routes.get(airline_id, []))
        elif from_place and to_place:
            candidate = self._place_routes(from_place) & self._place_routes(to_place)
        elif from_place:
            candidate = self._place_routes(from_place)
        elif to_place:
            candidate = self._place_routes(to_place)
        elif cc_from or cc_to:
            candidate = set(range(len(self.routes)))
        else:
            candidate = set(range(len(self.routes)))

        if airline_id is not None:
            for place in (from_place, to_place):
                if place:
                    candidate &= self._place_routes(place)
        if cc_from:
            candidate = {i for i in candidate if self.routes[i]["from"]["country_code"] == cc_from}
        if cc_to:
            candidate = {i for i in candidate if self.routes[i]["to"]["country_code"] == cc_to}
        if params.get("min_pax"):
            try:
                minimum = int(params["min_pax"])
                candidate = {i for i in candidate if self.routes[i]["passengers_per_year"] >= minimum}
            except ValueError:
                warnings.append(f"min_pax 不是整数: {params['min_pax']}")
        if params.get("max_km"):
            try:
                maximum = float(params["max_km"])
                candidate = {i for i in candidate if self.routes[i]["distance_km"] <= maximum}
            except ValueError:
                warnings.append(f"max_km 不是数字: {params['max_km']}")

        sort_field = str(params.get("sort") or "pax").lower()
        sort_map = {
            "pax": "passengers_per_year",
            "passengers": "passengers_per_year",
            "distance": "distance_km",
            "km": "distance_km",
            "ab": "passengers_ab",
            "ba": "passengers_ba",
            "year": "year",
            "id": "id",
            "from": "from_code",
            "to": "to_code",
        }
        field = sort_map.get(sort_field, "passengers_per_year")
        reverse = str(params.get("order") or "desc").lower() != "asc"

        def sort_key(i):
            r = self.routes[i]
            value = r["from"]["code"] if field == "from_code" else r["to"]["code"] if field == "to_code" else r.get(field, 0)
            return (value, i)

        ordered = sorted(candidate, key=sort_key, reverse=reverse)
        limit = max(1, min(int(params.get("limit", 50)), 500))
        offset = max(0, int(params.get("offset", 0)))
        page = ordered[offset:offset + limit]

        airline_counter: Counter = Counter()
        airport_counter: Counter = Counter()
        total_pax = 0
        for i in candidate:
            r = self.routes[i]
            total_pax += r["passengers_per_year"]
            airline_counter.update(r["airline_ids"])
            airport_counter.update((r["from"]["index"], r["to"]["index"]))

        result = {
            "query": {k: v for k, v in params.items() if k not in ("token", "limit", "offset")},
            "from": from_place.json() if from_place else None,
            "to": to_place.json() if to_place else None,
            "airline": {"id": airline_id, "name": self.airlines[airline_id]} if airline_id is not None else None,
            "summary": {
                "total_routes": len(candidate),
                "returned": len(page),
                "offset": offset,
                "limit": limit,
                "total_passengers_per_year": total_pax,
                "top_airlines": [
                    {"id": k, "name": self.airlines[k], "route_count": count}
                    for k, count in airline_counter.most_common(10) if 0 <= k < len(self.airlines)
                ],
                "top_airports": [
                    {"code": self.airports[i]["code"], "route_count": count}
                    for i, count in airport_counter.most_common(10)
                ],
            },
            "routes": [self._route_json(i) for i in page],
            "warnings": warnings,
        }

        wants_connections = str(params.get("connections", "0")) in ("1", "true", "yes", "on")
        if wants_connections and from_place and to_place and from_place.kind != "country" and to_place.kind != "country":
            result["connections"] = self._connections(
                from_place, to_place, max(1, min(int(params.get("connections_limit", 20)), 100))
            )
        elif wants_connections:
            result["warnings"].append("connections 仅支持机场/城市端点，国家端点请使用 country_from/country_to")
        return result

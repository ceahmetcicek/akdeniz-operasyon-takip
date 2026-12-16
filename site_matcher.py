# -*- coding: utf-8 -*-
"""Saha ↔ kesinti eşleştirme indeksi.

analyze() her kesinti kaydı için 2.534 sahanın tamamını geziyordu; beş ayrı
döngüde (AEDAŞ planlı, MEDAŞ planlı, OEDAŞ, MEDAŞ arıza, AEDAŞ arıza) toplam
~2 s CPU. Bu modül sahaları önceden gruplar (il / temizlenmiş ilçe / normalize
ilçe) ve analyze()'a "bu kesintiyle hangi sahalar aday olabilir" sorusunu
yanıtlar; mahalle karşılaştırması gibi gerçekten sahaya özel olan kısımlar
çağıran tarafta kalır.

Kararlar birebir aynıdır: orijinal üçlü karşılaştırma
(`a == b or a in b or b in a`) burada da birebir uygulanır ve aynı ilçe
sorgusu birden çok kesintide geçtiği için sorgu bazında önbelleklenir.
Kanıt: test_match_equiv.py — donmuş gerçek veri (1.188 eşleşme) + sağlayıcı
başına sentetik vakalar (boş il, alt-metin ilçe, tarih penceresi, birleşme).
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set, Tuple


AKSA_CITIES = ('ANTALYA', 'BURDUR', 'ISPARTA')


class StationMatchIndex:
    """stations_pre listesi üzerinde il/ilçe ön gruplu aday sorguları."""

    def __init__(
        self,
        stations: Iterable[Dict[str, Any]],
        afyon_districts: Optional[Iterable[str]] = None,
        aksa_cities: Tuple[str, ...] = AKSA_CITIES,
    ) -> None:
        self.stations: List[Dict[str, Any]] = list(stations or [])
        self.aksa_cities: Tuple[str, ...] = tuple(aksa_cities or ())
        self.afyon_districts: Set[str] = set(afyon_districts or ())
        by_clean_ilce: Dict[str, List[int]] = {}
        by_norm_ilce: Dict[str, List[int]] = {}
        rows: List[Tuple[str, str, str, bool, bool]] = []
        for i, st in enumerate(self.stations):
            sil = st.get('station_il') or ''
            clean_ilce = st.get('clean_ilce') or ''
            norm_ilce = st.get('norm_ilce') or ''
            afyon = ('AFYON' in sil) or (clean_ilce in self.afyon_districts)
            aksa = any(c in sil for c in self.aksa_cities)
            rows.append((sil, clean_ilce, norm_ilce, afyon, aksa))
            by_clean_ilce.setdefault(clean_ilce, []).append(i)
            by_norm_ilce.setdefault(norm_ilce, []).append(i)
        self._rows: List[Tuple[str, str, str, bool, bool]] = rows
        self._by_clean_ilce: Dict[str, List[int]] = by_clean_ilce
        self._by_norm_ilce: Dict[str, List[int]] = by_norm_ilce
        self._cache_clean: Dict[str, List[int]] = {}
        self._cache_norm: Dict[str, List[int]] = {}

    # --- aday seçimi ------------------------------------------------------
    def _candidates(
        self,
        query: str,
        index: Dict[str, List[int]],
        cache: Dict[str, List[int]],
    ) -> List[int]:
        """`key == query or query in key or key in query` sağlayan saha indeksleri.

        Bir sorgu tipik olarak yüzlerce kesintide tekrar eder (aynı ilçe), bu
        yüzden sonuç sorgu bazında önbelleklenir.
        """
        hit = cache.get(query)
        if hit is not None:
            return hit
        if not query:
            # '' her anahtarın alt-metni -> orijinal kodda tüm sahalar eşleşir.
            hit = [i for idxs in index.values() for i in idxs]
        else:
            hit = [i for k, idxs in index.items()
                   if k == query or query in k or k in query
                   for i in idxs]
        # Sıralama önemli: orijinal döngü sahaları liste sırasında geziyordu;
        # eşleşme listesinin sırası (UI tablosu) aynı kalmalı.
        hit.sort()
        cache[query] = hit
        return hit

    # --- sağlayıcı sorguları (orijinal koşulların aynısı) -----------------
    def aedas_planned(self, city_norm: str, clean_county: str) -> Iterable[Dict[str, Any]]:
        """AEDAŞ planlı: şehir toleranslı + ilçe üçlü karşılaştırma."""
        for i in self._candidates(clean_county, self._by_clean_ilce, self._cache_clean):
            sil, _clean, _norm, _afyon, aksa = self._rows[i]
            if not sil or aksa or (city_norm and city_norm in sil):
                yield self.stations[i]

    def medas_planned(self, il_adi: str, clean_outage_ilce: str) -> Iterable[Dict[str, Any]]:
        """MEDAŞ planlı: şehir eşitliği (boş şehir serbest) + ilçe üçlüsü."""
        for i in self._candidates(clean_outage_ilce, self._by_clean_ilce, self._cache_clean):
            sil = self._rows[i][0]
            if not sil or sil == il_adi:
                yield self.stations[i]

    def oedas(self, clean_dist: str) -> Iterable[Dict[str, Any]]:
        """OEDAŞ: Afyon üyeliği + ilçe üçlüsü."""
        dist_is_afyon = clean_dist in self.afyon_districts
        for i in self._candidates(clean_dist, self._by_clean_ilce, self._cache_clean):
            sil, _clean, _norm, afyon, _aksa = self._rows[i]
            if afyon or (dist_is_afyon and not sil):
                yield self.stations[i]

    def medas_active(self, il_adi: str, ilce_norm: str, mahalle_norm: str) -> Iterable[Dict[str, Any]]:
        """MEDAŞ arıza: şehir eşitliği + normalize ilçe üçlüsü + mahalle alt-metni."""
        for i in self._candidates(ilce_norm, self._by_norm_ilce, self._cache_norm):
            row = self._rows[i]
            if row[0] == il_adi and (self.stations[i].get('norm_mah') or '') in mahalle_norm:
                yield self.stations[i]

    def aedas_active(self, ilceler_clean: Iterable[str]) -> Iterable[Dict[str, Any]]:
        """AEDAŞ arıza: şehir toleranslı + ilçe listesi üçlüsü.

        Orijinal döngü sahaları sırayla gezdiği ve bir saha birden fazla ilçeyle
        eşleşebildiği için adaylar sırayla (tek kez) döndürülür; sonuç listesi
        daha sonra (saha, outage_no) ile tekilleştirildiğinden çıktı aynı kalır.
        """
        selected: Set[int] = set()
        for ic in ilceler_clean or ():
            for i in self._candidates(ic, self._by_clean_ilce, self._cache_clean):
                selected.add(i)
        for i in sorted(selected):
            sil, _clean, _norm, _afyon, aksa = self._rows[i]
            if not sil or aksa:
                yield self.stations[i]

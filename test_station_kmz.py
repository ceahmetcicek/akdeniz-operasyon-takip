# -*- coding: utf-8 -*-
"""Saha listesi kaynağı: Excel (başlık satırı/sayfa otomatik) + KMZ/KML.

Neden: kullanıcı "Excel'i okumuyor" dediğinde dosya çoğu zaman **hata vermeden
0 saha** dönüyordu (üstte rapor başlığı satırı olan, İl sütunu olmayan ya da
verisi ilk sayfada olmayan dosyalar). Bu test hem o durumları hem de Excel'siz
KMZ/KML okumasını kilitler.

Kendi kendine yeten test: kullanıcı dosyasına ihtiyaç duymaz, geçici dosyalar
üretir (gerçek bir KMZ = zip içinde doc.kml).
"""
import os
import shutil
import sys
import tempfile
import zipfile

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
sys.path.insert(0, BASE)

import pandas as pd
import app as appmod
import station_kmz

results = []


def check(name, cond, detail=''):
    results.append(bool(cond))
    print('%s :: %s%s' % ('PASS' if cond else 'FAIL', name, (' ' + detail) if detail else ''), flush=True)


COLS = {
    'Saha İsmi': ['V6825 LÜTFİ ELVAN KÖYÜ', 'A1000 TEST SAHA'],
    'İl': ['ANTALYA', 'KONYA'],
    'İlçe': ['MANAVGAT', 'SELÇUKLU'],
    'Mahalle': ['LÜTFİ ELVAN', 'AKADEMİ'],
}

KML_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <name>Saha Listesi</name>
    {body}
  </Document>
</kml>
"""


def kml_placemark(name, lat, lon, ext=None):
    ext_xml = ''
    if ext:
        ext_xml = '<ExtendedData>' + ''.join(
            '<Data name="%s"><value>%s</value></Data>' % (k, v) for k, v in ext.items()) + '</ExtendedData>'
    return ("<Placemark><name>%s</name>%s<Point><coordinates>%s,%s,0</coordinates></Point></Placemark>"
            % (name, ext_xml, lon, lat))


def write_kmz(path, kml_text):
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('doc.kml', kml_text)


tmpdir = tempfile.mkdtemp(prefix='saha_kmz_')
try:
    api = appmod.Api()

    # --- T1: KMZ — klasör yolundan il/ilçe, Point'ten koordinat ---------------
    body = ('<Folder><name>ANTALYA</name><Folder><name>MANAVGAT</name>'
            + kml_placemark('V6825 LÜTFİ ELVAN KÖYÜ', 36.78, 31.44,
                            {'Kod': 'V6825', 'Mahalle': 'Lütfi Elvan',
                             'Tower_Height': '42', 'Site_Type': 'KULE'})
            + kml_placemark('V6826 OYMAPINAR', 36.90, 31.50, {'Kod': 'V6826', 'Mahalle': 'Oymapınar'})
            + '</Folder></Folder>'
            + '<Folder><name>KONYA</name><Folder><name>SELÇUKLU</name>'
            + kml_placemark('A1000 TEST SAHA', 37.87, 32.49, {'Kod': 'A1000', 'Mahalle': 'Akademi'})
            + '</Folder></Folder>')
    kmz_path = os.path.join(tmpdir, 'Saha_Listesi.kmz')
    write_kmz(kmz_path, KML_TEMPLATE.format(body=body))

    r1 = api.load_stations_only(kmz_path)
    check('T1 KMZ yüklendi', r1.get('success') and r1.get('totalStations') == 3,
          'istasyon=%s hata=%s' % (r1.get('totalStations'), r1.get('error')))
    check('T1b kaynak kmz', r1.get('source') == 'kmz', str(r1.get('source')))
    st = {s['saha']: s for s in (r1.get('stations') or [])}
    first = st.get('V6825 LÜTFİ ELVAN KÖYÜ', {})
    check('T1c il klasörden', first.get('il') == 'ANTALYA', str(first.get('il')))
    check('T1d ilçe klasörden', first.get('ilce') == 'MANAVGAT', str(first.get('ilce')))
    check('T1e mahalle ExtendedData', first.get('mahalle') == 'Lütfi Elvan', str(first.get('mahalle')))
    check('T1f koordinat ek sütunda',
          first.get('extra', {}).get('Enlem') == '36.78' and first.get('extra', {}).get('Boylam') == '31.44',
          str({k: first.get('extra', {}).get(k) for k in ('Enlem', 'Boylam')}))
    check('T1g ek kolonlar korundu', set(r1.get('extraCols') or []) >= {'Kod', 'Enlem', 'Boylam', 'Açıklama'} or
          set(r1.get('extraCols') or []) >= {'Kod', 'Enlem', 'Boylam'}, str(r1.get('extraCols')))
    check('T1h ikinci il KONYA', st.get('A1000 TEST SAHA', {}).get('il') == 'KONYA',
          str(st.get('A1000 TEST SAHA', {}).get('il')))
    check('T1i 3D alanları (Tower_Height/Site_Type) korundu',
          first.get('extra', {}).get('Tower_Height') == '42' and
          first.get('extra', {}).get('Site_Type') == 'KULE',
          str({k: first.get('extra', {}).get(k) for k in ('Tower_Height', 'Site_Type')}))

    # --- T2: düz KML + ExtendedData il/ilçe/mahalle --------------------------
    kml_path = os.path.join(tmpdir, 'duz.kml')
    with open(kml_path, 'w', encoding='utf-8') as f:
        f.write(KML_TEMPLATE.format(body=kml_placemark(
            'B3263 GAZİPAŞA İNAL', 36.27, 32.31,
            {'İl': 'Antalya', 'İlçe': 'Gazipaşa', 'Mahalle': 'İnal'})))
    r2 = api.load_stations_only(kml_path)
    s2 = (r2.get('stations') or [{}])[0]
    check('T2 düz KML okundu', r2.get('success') and r2.get('totalStations') == 1,
          'istasyon=%s hata=%s' % (r2.get('totalStations'), r2.get('error')))
    check('T2b alanlardan il/ilçe/mahalle',
          (s2.get('il', '').upper(), s2.get('ilce'), s2.get('mahalle')) == ('ANTALYA', 'Gazipaşa', 'İnal'),
          '%s/%s/%s' % (s2.get('il'), s2.get('ilce'), s2.get('mahalle')))

    # --- T3: üstte başlık satırı olan Excel (eski hâlde 0 saha dönüyordu) ----
    titled = os.path.join(tmpdir, 'ustte_baslik.xlsx')
    with pd.ExcelWriter(titled) as w:
        pd.DataFrame([['SAHA LİSTESİ', None, None, None],
                      ['Rapor tarihi: 01.06.2026', None, None, None]]).to_excel(
            w, index=False, header=False, startrow=0)
        pd.DataFrame(COLS).to_excel(w, index=False, startrow=2)
    r3 = api.load_stations_only(titled)
    check('T3 başlık 3. satırda olan Excel okundu', r3.get('success') and r3.get('totalStations') == 2,
          'istasyon=%s hata=%s' % (r3.get('totalStations'), r3.get('error')))

    # --- T4: veri 2. sayfada (Kapak + Liste) --------------------------------
    two_sheets = os.path.join(tmpdir, 'kapak.xlsx')
    with pd.ExcelWriter(two_sheets) as w:
        pd.DataFrame({'bos': ['kapak']}).to_excel(w, index=False, sheet_name='Kapak')
        pd.DataFrame(COLS).to_excel(w, index=False, sheet_name='Liste')
    r4 = api.load_stations_only(two_sheets)
    check('T4 veri 2. sayfadan okundu', r4.get('success') and r4.get('totalStations') == 2,
          'istasyon=%s hata=%s' % (r4.get('totalStations'), r4.get('error')))
    check('T4b hangi sayfa olduğu yazıldı', 'Liste' in (r4.get('warning') or ''), str(r4.get('warning')))

    # --- T5: İl sütunu YOK, il ilçeden tamamlanır ---------------------------
    no_il = os.path.join(tmpdir, 'il_yok.xlsx')
    pd.DataFrame({
        'Saha İsmi': ['V6825 LÜTFİ ELVAN KÖYÜ', 'A1000 TEST SAHA'],
        'İlçe': ['MANAVGAT', 'SELÇUKLU'],
        'Mahalle': ['LÜTFİ ELVAN', 'AKADEMİ'],
    }).to_excel(no_il, index=False)
    r5 = api.load_stations_only(no_il)
    s5 = {s['saha']: s for s in (r5.get('stations') or [])}
    check('T5 il sütunu yok → satırlar yine listelendi', r5.get('totalStations') == 2,
          'istasyon=%s' % r5.get('totalStations'))
    check('T5b il ilçeden tamamlandı', s5.get('V6825 LÜTFİ ELVAN KÖYÜ', {}).get('il') == 'ANTALYA',
          '%s · %s' % (s5.get('V6825 LÜTFİ ELVAN KÖYÜ', {}).get('il'), r5.get('warning')))

    # --- T6: hedef il yok → sessiz boş liste YOK, uyarı var -----------------
    other_city = os.path.join(tmpdir, 'izmir.xlsx')
    pd.DataFrame({'Saha İsmi': ['X1 İZMİR SAHA'], 'İl': ['İZMİR'], 'İlçe': ['KONAK'], 'Mahalle': ['ALSANCAK']}
                 ).to_excel(other_city, index=False)
    r6 = api.load_stations_only(other_city)
    check('T6 hedef il yoksa satırlar yine listelenir', r6.get('totalStations') == 1,
          'istasyon=%s' % r6.get('totalStations'))
    check('T6b uyarı verildi', 'hedef il' in (r6.get('warning') or ''), str(r6.get('warning')))

    # --- T7: bozuk dosya → Türkçe hata -------------------------------------
    broken = os.path.join(tmpdir, 'bozuk.xlsx')
    with open(broken, 'wb') as f:
        f.write(b'bu bir excel degil')
    r7 = api.load_stations_only(broken)
    check('T7 bozuk dosya hata verdi', not r7.get('success'), str(r7.get('error'))[:70])
    check('T7b hata mesajı Türkçe/çözüm önerili',
          'okunamadı' in (r7.get('error') or '').lower() or 'kaydedin' in (r7.get('error') or '').lower(),
          str(r7.get('error'))[:70])

    # --- T8: placemark yok → anlaşılır hata --------------------------------
    empty_kmz = os.path.join(tmpdir, 'bos.kmz')
    write_kmz(empty_kmz, KML_TEMPLATE.format(body=''))
    r8 = api.load_stations_only(empty_kmz)
    check('T8 boş KMZ anlaşılır hata', not r8.get('success') and 'Placemark' in (r8.get('error') or ''),
          str(r8.get('error'))[:70])

    # --- T9: is_kmz_path / find_excel_files KMZ'i listeler ------------------
    check('T9 is_kmz_path', station_kmz.is_kmz_path('a.KMZ') and not station_kmz.is_kmz_path('a.xlsx'), '')
    app_kmz = os.path.join(BASE, '_tmp_listelenen.kmz')
    try:
        write_kmz(app_kmz, KML_TEMPLATE.format(body=kml_placemark('TEST', 36.0, 31.0)))
        listed = [f for f in api.find_excel_files() if f['name'] == '_tmp_listelenen.kmz']
        check('T9b find_excel_files KMZ gösteriyor', listed and listed[0].get('kind') == 'kmz', str(listed))
    finally:
        try:
            os.remove(app_kmz)
        except OSError:
            pass

    # --- T9c: saha sütunu yok → bulunan kolonlar yazılır (sessiz boş isim yok) ---
    no_saha = os.path.join(tmpdir, 'saha_sutunsuz.xlsx')
    pd.DataFrame({'Kod': ['V6825'], 'Adres': ['Manavgat']}).to_excel(no_saha, index=False)
    r9 = api.load_stations_only(no_saha)
    check('T9c saha sütunu yokken anlaşılır hata',
          not r9.get('success') and 'saha adı sütunu' in (r9.get('error') or '')
          and 'Kod' in (r9.get('error') or ''), str(r9.get('error'))[:90])

    # --- T11: Google Earth çıktısı — alanlar description TABLOSUNDA ---------
    # (site_naskin.kml gibi: ExtendedData yok, il/ilçe <td>City</td> satırında)
    def tablo(city, ilce, mah, name4g=''):
        rows = [('4G_Site_ID', 'L1'), ('4G_Site_Name', name4g),
                ('City', city), ('District', ilce), ('Neighborhood', mah),
                ('Site_Address', '%s KOYU ... %s / %s' % (mah, ilce, city))]
        inner = ''.join('<tr><td>%s</td><td>%s</td></tr>' % (k, v) for k, v in rows)
        return '<description><![CDATA[<br><table border="1">%s</table>]]></description>' % inner

    def pm_tablo(name, lat, lon, desc):
        nm = '<name>%s</name>' % name if name else ''
        return ('<Placemark>%s%s<Point><coordinates>%s,%s,0</coordinates></Point></Placemark>'
                % (nm, desc, lon, lat))

    body11 = (pm_tablo('EN03_1_TEST', 36.1, 30.1, tablo('ANTALYA', 'KUMLUCA', 'MERKEZ'))
              # aynı ad + aynı nokta = birebir tekrar → bir kez alınmalı
              + pm_tablo('EN03_1_TEST', 36.1, 30.1, tablo('ANTALYA', 'KUMLUCA', 'MERKEZ'))
              # adı olmayan, adı yalnız 4G_Site_Name alanında olan placemark
              + pm_tablo('', 36.2, 30.2, tablo('ANTALYA', 'FİNİKE', 'KALE', 'EN03_2_ISIMSIZ')))
    kml11 = os.path.join(tmpdir, 'google_earth.kml')
    with open(kml11, 'w', encoding='utf-8') as f:
        f.write(KML_TEMPLATE.format(body=body11))

    r11 = api.load_stations_only(kml11)
    st11 = r11.get('stations') or []
    by_name = {s['saha']: s for s in st11}
    check('T11 description tablosundan il/ilçe',
          r11.get('success') and len(st11) == 2
          and by_name.get('EN03_1_TEST', {}).get('il', '').upper() == 'ANTALYA'
          and by_name.get('EN03_1_TEST', {}).get('ilce') == 'KUMLUCA'
          and by_name.get('EN03_1_TEST', {}).get('mahalle') == 'MERKEZ',
          'istasyon=%s il/ilçe=%s/%s' % (len(st11),
                                        by_name.get('EN03_1_TEST', {}).get('il'),
                                        by_name.get('EN03_1_TEST', {}).get('ilce')))
    check('T11b ad yoksa 4G_Site_Name kullanıldı', 'EN03_2_ISIMSIZ' in by_name,
          ','.join(sorted(by_name)))
    check('T11c birebir tekrar tek satıra indi',
          len(st11) == 2 and 'tekrar' in (r11.get('warning') or ''), str(r11.get('warning'))[:80])

    # --- T10: KMZ'den düzenleme yazımı reddedilir (salt okunur) ------------
    api.load_stations_only(kmz_path)
    r10 = api.save_station_field('V6825 LÜTFİ ELVAN KÖYÜ', 'Kod', 'X')
    check('T10 KMZ düzenlemesi reddedildi', not r10.get('success') and 'KMZ' in (r10.get('error') or ''),
          str(r10.get('error'))[:70])
finally:
    shutil.rmtree(tmpdir, ignore_errors=True)

ok = sum(1 for r in results if r)
print('\nSONUC: %d/%d PASS' % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)

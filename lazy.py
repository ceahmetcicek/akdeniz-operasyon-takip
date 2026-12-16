# -*- coding: utf-8 -*-
"""pandas'ı ilk kullanımda içe aktaran vekil (açılışta ~0,25 sn kazandırır; yalnız Excel okurken gerekir).

Tek örnek `pd` tüm modüllerce paylaşılır: testlerin `app.pd.read_excel` yamaları bu yüzden her yerde geçerlidir.
"""


class _LazyPandas:
    def __getattr__(self, name):
        import pandas
        return getattr(pandas, name)


pd = _LazyPandas()

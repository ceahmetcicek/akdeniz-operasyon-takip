# -*- coding: utf-8 -*-
"""OSSFace: giriş bilgileri (ayarlar) + Chrome'suz oturum (tarayıcısız giriş).

Chrome yolu bu modülden tamamen bağımsızdır; buradaki oturum yalnız kullanıcı "tarayıcısız
giriş yap" dediğinde kurulur. Kullanıcı adı/şifre oss_credentials'ta (DPAPI ile) saklanır.
"""
import oss_credentials
import oss_session
import logging_config
logger = logging_config.get_logger(__name__)


class OssMixin:
    # ----- giriş bilgileri (ayarlar) -----
    def oss_get_credentials(self):
        """Ayarlar ekranı: kayıtlı kullanıcı adı + şifre kayıtlı mı (şifrenin kendisi DÖNMEZ)."""
        try:
            st = oss_credentials.status()
            st['logged_in'] = self._oss_is_logged_in()
            return {'success': True, **st}
        except Exception as e:
            logger.error("OSSFace giriş bilgisi okunamadı", extra={"error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    def oss_save_credentials(self, data):
        """{username, password?} — şifre boşsa kayıtlı şifre korunur."""
        data = data or {}
        try:
            res = oss_credentials.save(data.get('username'), data.get('password') or None)
            if res.get('success'):
                logger.info("OSSFace giriş bilgisi kaydedildi", extra={"kullanici": res.get('username')})
            return res
        except Exception as e:
            logger.error("OSSFace giriş bilgisi kaydedilemedi", extra={"error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}

    def oss_clear_credentials(self):
        try:
            return oss_credentials.clear()
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def _oss_is_logged_in(self):
        s = getattr(self, '_oss_sess', None)
        try:
            return bool(s and s.is_logged_in())
        except Exception:
            return False

    def oss_login_status(self):
        s = getattr(self, '_oss_sess', None)
        waiting = bool(s and s.two_factor)
        return {'success': True, 'logged_in': self._oss_is_logged_in(),
                'awaiting_code': waiting,
                'entity': (s.two_factor or {}).get('entity') if waiting else None}

    def oss_login_begin(self):
        """Kayıtlı kullanıcı adı/şifre ile girişi başlatır. SMS gerekiyorsa 'awaiting_code' döner."""
        user = oss_credentials.get_username()
        pwd = oss_credentials.get_password()
        if not user or not pwd:
            return {'success': False, 'error': 'Önce Ayarlar\'dan kullanıcı adı ve şifreyi kaydedin.'}
        try:
            self._oss_sess = oss_session.OssSession()
            r = self._oss_sess.begin(user, pwd)
        except Exception as e:
            logger.error("OSSFace tarayıcısız giriş hatası", extra={"error": f"{type(e).__name__}: {e}"})
            return {'success': False, 'error': str(e)}
        if r.get('status') == 'need_2fa':
            sc = self._oss_sess.send_code()
            return {'success': True, 'awaiting_code': True, 'entity': r.get('entity'),
                    'sms': sc.get('status') == 'ok', 'sms_error': sc.get('error')}
        if r.get('status') == 'ok':
            logger.info("OSSFace tarayıcısız giriş tamam (2FA yok)")
            return {'success': True, 'logged_in': True}
        return {'success': False, 'error': r.get('error') or 'giriş başarısız'}

    def oss_login_resend_code(self):
        s = getattr(self, '_oss_sess', None)
        if not (s and s.two_factor):
            return {'success': False, 'error': 'Önce girişi başlatın.'}
        sc = s.send_code()
        return {'success': sc.get('status') == 'ok', 'error': sc.get('error')}

    def oss_login_verify(self, code):
        """SMS kodunu doğrular ve oturumu açar."""
        s = getattr(self, '_oss_sess', None)
        if not s:
            return {'success': False, 'error': 'Önce girişi başlatın.'}
        try:
            r = s.verify(code)
        except Exception as e:
            return {'success': False, 'error': str(e)}
        if r.get('status') == 'ok':
            logger.info("OSSFace tarayıcısız giriş tamam (SMS doğrulandı)")
            return {'success': True, 'logged_in': True}
        return {'success': False, 'error': r.get('error') or 'kod doğrulanamadı'}

    def oss_logout(self):
        s = getattr(self, '_oss_sess', None)
        if s:
            s.logout()
        return {'success': True, 'logged_in': False}

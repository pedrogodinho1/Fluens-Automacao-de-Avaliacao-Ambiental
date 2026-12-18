import atexit
import os
import tempfile

# Isola monitoramento e autenticação em SQLite temporários para nunca tocar instance/auth.db durante os testes
_TEMP_DB_FD, TEMP_DB_PATH = tempfile.mkstemp(prefix='fluens_ref_test_', suffix='.db')
os.close(_TEMP_DB_FD)
_TEMP_AUTH_FD, TEMP_AUTH_PATH = tempfile.mkstemp(prefix='fluens_auth_test_', suffix='.db')
os.close(_TEMP_AUTH_FD)

os.environ['SQLALCHEMY_DATABASE_URI'] = f"sqlite:///{TEMP_DB_PATH}"
os.environ['SQLALCHEMY_AUTH_DATABASE_URI'] = f"sqlite:///{TEMP_AUTH_PATH}"
os.environ['SECRET_KEY'] = 'fluens-test-secret-key-2026'
os.environ['EMAIL_PROVIDER'] = 'simulacao'
os.environ['ADMIN_NOME'] = 'Administrador Teste'
os.environ['ADMIN_EMAIL'] = 'admin@fluens.local'
os.environ['ADMIN_SENHA'] = 'Admin@123'


def _limpar_bancos_temporarios():
    try:
        from app import app, db
        with app.app_context():
            db.session.remove()
            for engine in db.engines.values():
                engine.dispose()
    except Exception:
        pass
    for caminho in (TEMP_DB_PATH, TEMP_AUTH_PATH):
        for sufixo in ('', '-wal', '-shm'):
            alvo = caminho + sufixo
            if os.path.exists(alvo):
                try:
                    os.remove(alvo)
                except OSError:
                    pass


atexit.register(_limpar_bancos_temporarios)

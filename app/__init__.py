from datetime import timedelta
import os
import secrets
from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, request, url_for
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from sqlalchemy.engine import Engine

load_dotenv()

app = Flask(__name__)

# Guarda o SQLite dentro da pasta instance/ para não versionar dados locais no git
basedir = os.path.abspath(os.path.dirname(__file__))
project_dir = os.path.dirname(basedir)
instance_dir = os.path.join(project_dir, 'instance')
os.makedirs(instance_dir, exist_ok=True)

app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY') or secrets.token_hex(32)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
app.config['TEMPLATES_AUTO_RELOAD'] = os.environ.get('FLASK_DEBUG', 'false').lower() == 'true'
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('SESSION_COOKIE_SECURE', 'false').lower() == 'true'
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(hours=12)
app.config['REMEMBER_COOKIE_DURATION'] = timedelta(days=14)
app.config['REMEMBER_COOKIE_HTTPONLY'] = True
app.config['REMEMBER_COOKIE_SAMESITE'] = 'Lax'
app.config['REMEMBER_COOKIE_SECURE'] = app.config['SESSION_COOKIE_SECURE']
app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get(
    'SQLALCHEMY_DATABASE_URI',
    f"sqlite:///{os.path.join(instance_dir, 'monitoramento.db')}"
)
app.config['SQLALCHEMY_BINDS'] = {
    'auth': os.environ.get(
        'SQLALCHEMY_AUTH_DATABASE_URI',
        f"sqlite:///{os.path.join(instance_dir, 'auth.db')}"
    ),
}
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 31536000
app.json.sort_keys = False

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'auth.login'
login_manager.session_protection = 'basic'


@event.listens_for(Engine, 'connect')
def _configurar_pragmas_sqlite(dbapi_connection, _connection_record):
    """Ativa WAL, foreign_keys, busy_timeout e secure_delete em conexões SQLite (inclui auth.db)."""
    if type(dbapi_connection).__module__ != 'sqlite3':
        return
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute('PRAGMA foreign_keys = ON')
        cursor.execute('PRAGMA journal_mode = WAL')
        cursor.execute('PRAGMA synchronous = NORMAL')
        cursor.execute('PRAGMA busy_timeout = 5000')
        cursor.execute('PRAGMA secure_delete = ON')
    finally:
        cursor.close()


# Rotas, modelos e semente do banco de referência precisam vir no final para evitar import circular
from app import models, routes
from app.admin_routes import admin_bp
from app.alertas_routes import alertas_bp
from app.auth_routes import auth_bp
from app.auth_service import carregar_usuario_por_token_id, url_destino_segura
from app.ia_routes import ia_bp
from app.parecer_routes import parecer_bp
from app.tendencias_routes import tendencias_bp
from app.seed import garantir_banco_referencia


@login_manager.user_loader
def _carregar_usuario_sessao(user_token_id: str):
    return carregar_usuario_por_token_id(user_token_id)


@login_manager.unauthorized_handler
def _tratar_nao_autenticado():
    if request.path.startswith('/api/') or request.is_json:
        return jsonify({'erro': 'Autenticação necessária para acessar este recurso.'}), 401
    proximo = url_destino_segura(request.full_path.rstrip('?'), padrao='/')
    return redirect(url_for('auth.login', next=proximo))


app.register_blueprint(admin_bp)
app.register_blueprint(alertas_bp)
app.register_blueprint(auth_bp)
app.register_blueprint(ia_bp)
app.register_blueprint(parecer_bp)
app.register_blueprint(tendencias_bp)
garantir_banco_referencia()

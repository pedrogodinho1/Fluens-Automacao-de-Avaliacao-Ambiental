import os
import secrets
from dotenv import load_dotenv
from flask import Flask
from flask_sqlalchemy import SQLAlchemy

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
app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get(
    'SQLALCHEMY_DATABASE_URI',
    f"sqlite:///{os.path.join(instance_dir, 'monitoramento.db')}"
)
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 31536000
app.json.sort_keys = False

db = SQLAlchemy(app)

# Rotas, modelos e semente do banco de referência precisam vir no final para evitar import circular
from app import models, routes
from app.alertas_routes import alertas_bp
from app.ia_routes import ia_bp
from app.parecer_routes import parecer_bp
from app.tendencias_routes import tendencias_bp
from app.seed import garantir_banco_referencia

app.register_blueprint(alertas_bp)
app.register_blueprint(ia_bp)
app.register_blueprint(parecer_bp)
app.register_blueprint(tendencias_bp)
garantir_banco_referencia()

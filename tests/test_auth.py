import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

# Configura dois SQLite temporários antes de importar o app para isolar monitoramento e auth dos bancos locais
_TEMP_DB_FD, _TEMP_DB_PATH = tempfile.mkstemp(prefix='fluens_ref_test_', suffix='.db')
os.close(_TEMP_DB_FD)
_TEMP_AUTH_FD, _TEMP_AUTH_PATH = tempfile.mkstemp(prefix='fluens_auth_test_', suffix='.db')
os.close(_TEMP_AUTH_FD)
os.environ['SQLALCHEMY_DATABASE_URI'] = f"sqlite:///{_TEMP_DB_PATH}"
os.environ['SQLALCHEMY_AUTH_DATABASE_URI'] = f"sqlite:///{_TEMP_AUTH_PATH}"
os.environ['SECRET_KEY'] = 'fluens-test-secret-key-2026'
os.environ['EMAIL_PROVIDER'] = 'simulacao'
os.environ['ADMIN_NOME'] = 'Administrador Teste'
os.environ['ADMIN_EMAIL'] = 'admin@fluens.local'
os.environ['ADMIN_SENHA'] = 'Admin@123'

from app import app, db
from app.auth_routes import limpar_rate_limiters_auth
from app.auth_service import admin_required, gerar_token_redefinicao, url_destino_segura
from app.models import Usuario
from app.seed import garantir_banco_auth, garantir_banco_referencia


@app.route('/api/_teste/admin-only')
@admin_required
def _rota_teste_admin():
    return {'ok': True}, 200


class TestAutenticacaoBackend(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.config['TESTING'] = True
        app.config['RATELIMIT_ENABLED'] = False

    @classmethod
    def tearDownClass(cls):
        with app.app_context():
            db.session.remove()
            for engine in db.engines.values():
                engine.dispose()
        for caminho in (_TEMP_DB_PATH, _TEMP_AUTH_PATH):
            if os.path.exists(caminho):
                try:
                    os.remove(caminho)
                except OSError:
                    pass

    def setUp(self):
        app.config['RATELIMIT_ENABLED'] = False
        limpar_rate_limiters_auth()
        garantir_banco_referencia(recriar=True, verboso=False)
        garantir_banco_auth(recriar=True, verboso=False)
        self.client = app.test_client()

    def _obter_csrf(self, client=None) -> str:
        cli = client or self.client
        resp = cli.get('/api/auth/csrf')
        self.assertEqual(resp.status_code, 200)
        return resp.get_json()['csrf_token']

    def _headers_csrf(self, token: str | None = None, client=None) -> dict:
        tok = token or self._obter_csrf(client=client)
        return {'X-CSRF-Token': tok}

    def test_seed_cria_admin_inicial_sem_expor_senha(self):
        with app.app_context():
            admin = Usuario.query.filter_by(papel='admin').first()
            self.assertIsNotNone(admin)
            self.assertTrue(admin.eh_admin)
            self.assertTrue(admin.ativo)
            self.assertNotEqual(admin.senha_hash, 'Admin@123')
            self.assertTrue(admin.verificar_senha('Admin@123'))
            dados = admin.para_dict()
            self.assertNotIn('senha_hash', dados)
            self.assertEqual(dados['papel'], 'admin')

    def test_rotas_internas_exigem_autenticacao(self):
        for rota in ('/', '/importar-pdf', '/dashboard', '/tendencias', '/assistente-ia'):
            resp = self.client.get(rota)
            self.assertEqual(resp.status_code, 302, f"Rota {rota} deveria redirecionar para login")
            self.assertIn('/login', resp.headers.get('Location', ''))

        for rota_api in ('/api/dashboard', '/api/tendencias', '/api/ia/status', '/api/auth/me'):
            resp = self.client.get(rota_api)
            self.assertEqual(resp.status_code, 401, f"Rota {rota_api} deveria retornar 401")

        # Rotas públicas e arquivos estáticos permanecem acessíveis
        self.assertEqual(self.client.get('/login').status_code, 200)
        self.assertEqual(self.client.get('/cadastro').status_code, 200)
        self.assertEqual(self.client.get('/esqueci-senha').status_code, 200)
        with self.client.get('/static/images/fluens-logo.png') as resp_logo:
            self.assertEqual(resp_logo.status_code, 200)

    def test_csrf_bloqueia_post_sem_token(self):
        for rota in ('/api/auth/login', '/api/auth/cadastro', '/api/auth/logout', '/api/auth/esqueci-senha'):
            resp = self.client.post(rota, json={'email': 'a@b.com'})
            self.assertEqual(resp.status_code, 403, f"Rota {rota} deveria exigir CSRF")

    def test_cadastro_valido_bloqueia_escalonamento_e_autentica(self):
        headers = self._headers_csrf()
        resp = self.client.post(
            '/api/auth/cadastro',
            json={
                'nome': '  Maria   Silva ',
                'email': '  MARIA@Fluens.com  ',
                'senha': 'Senha123',
                'confirmar_senha': 'Senha123',
                'papel': 'admin',  # Tentativa indevida de escalonamento deve ser ignorada
            },
            headers=headers,
        )
        self.assertEqual(resp.status_code, 201)
        corpo = resp.get_json()
        self.assertTrue(corpo['sucesso'])
        self.assertEqual(corpo['usuario']['nome'], 'Maria Silva')
        self.assertEqual(corpo['usuario']['email'], 'maria@fluens.com')
        self.assertEqual(corpo['usuario']['papel'], 'usuario')
        self.assertFalse(corpo['usuario']['eh_admin'])
        self.assertTrue(corpo.get('csrf_token'))

        # Já autenticado, acessa todas as páginas internas
        for rota in ('/', '/importar-pdf', '/dashboard', '/tendencias', '/assistente-ia'):
            self.assertEqual(self.client.get(rota).status_code, 200)

        me = self.client.get('/api/auth/me')
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.get_json()['usuario']['email'], 'maria@fluens.com')

        # E-mail duplicado (mesmo com caixa diferente) retorna 409
        csrf_novo = corpo['csrf_token']
        dup = self.client.post(
            '/api/auth/cadastro',
            json={
                'nome': 'Outra Maria',
                'email': 'maria@fluens.com',
                'senha': 'Senha123',
                'confirmar_senha': 'Senha123',
            },
            headers={'X-CSRF-Token': csrf_novo},
        )
        self.assertEqual(dup.status_code, 409)

    def test_validacoes_cadastro_invalidos(self):
        headers = self._headers_csrf()
        casos = [
            {'nome': 'A', 'email': 'ok@fluens.com', 'senha': 'Senha123', 'confirmar_senha': 'Senha123'},
            {'nome': 'Nome Valido', 'email': 'email-invalido', 'senha': 'Senha123', 'confirmar_senha': 'Senha123'},
            {'nome': 'Nome Valido', 'email': 'ok@fluens.com', 'senha': 'curta1', 'confirmar_senha': 'curta1'},
            {'nome': 'Nome Valido', 'email': 'ok@fluens.com', 'senha': 'semnumeros', 'confirmar_senha': 'semnumeros'},
            {'nome': 'Nome Valido', 'email': 'ok@fluens.com', 'senha': '12345678', 'confirmar_senha': '12345678'},
            {'nome': 'Nome Valido', 'email': 'ok@fluens.com', 'senha': 'Senha123', 'confirmar_senha': 'Diferente1'},
        ]
        for payload in casos:
            resp = self.client.post('/api/auth/cadastro', json=payload, headers=headers)
            self.assertEqual(resp.status_code, 400, f"Deveria rejeitar payload inválido: {payload}")

    def test_login_lembrar_open_redirect_e_conta_desativada(self):
        self.assertEqual(url_destino_segura('https://evil.com/phish'), '/')
        self.assertEqual(url_destino_segura('//evil.com/phish'), '/')
        self.assertEqual(url_destino_segura('/\\evil.com'), '/')
        self.assertEqual(url_destino_segura('/dashboard?campanha=todas'), '/dashboard?campanha=todas')

        headers = self._headers_csrf()
        # Credenciais incorretas e e-mail inexistente retornam a mesma mensagem 401
        r_err1 = self.client.post(
            '/api/auth/login',
            json={'email': 'admin@fluens.local', 'senha': 'Errada123'},
            headers=headers,
        )
        r_err2 = self.client.post(
            '/api/auth/login',
            json={'email': 'naoexiste@fluens.local', 'senha': 'Errada123'},
            headers=headers,
        )
        self.assertEqual(r_err1.status_code, 401)
        self.assertEqual(r_err2.status_code, 401)
        self.assertEqual(r_err1.get_json()['erro'], r_err2.get_json()['erro'])

        # Login válido com 'lembrar=True' e tentativa de Open Redirect no 'next'
        r_ok = self.client.post(
            '/api/auth/login',
            json={
                'email': 'ADMIN@FLUENS.LOCAL',
                'senha': 'Admin@123',
                'lembrar': True,
                'next': 'https://site-externo.com/roubar',
            },
            headers=headers,
        )
        self.assertEqual(r_ok.status_code, 200)
        dados = r_ok.get_json()
        self.assertEqual(dados['redirect_url'], '/')
        self.assertTrue(dados['lembrar'])
        self.assertIsNotNone(dados['usuario']['ultimo_login_em'])

        cookies_header = ' '.join(r_ok.headers.getlist('Set-Cookie'))
        self.assertIn('remember_token=', cookies_header)

        # Desativar a conta derruba imediatamente o acesso na próxima requisição
        with app.app_context():
            admin = Usuario.query.filter_by(email='admin@fluens.local').first()
            admin.ativo = False
            db.session.commit()

        self.assertEqual(self.client.get('/api/auth/me').status_code, 401)

        # Tentativa de novo login em conta desativada retorna 403
        headers_pos = self._headers_csrf()
        r_inativo = self.client.post(
            '/api/auth/login',
            json={'email': 'admin@fluens.local', 'senha': 'Admin@123'},
            headers=headers_pos,
        )
        self.assertEqual(r_inativo.status_code, 403)

    def test_logout_encerra_sessao_e_rotaciona_csrf(self):
        headers = self._headers_csrf()
        r_login = self.client.post(
            '/api/auth/login',
            json={'email': 'admin@fluens.local', 'senha': 'Admin@123'},
            headers=headers,
        )
        self.assertEqual(r_login.status_code, 200)
        csrf_autenticado = r_login.get_json()['csrf_token']
        self.assertNotEqual(csrf_autenticado, headers['X-CSRF-Token'])

        with self.assertNoLogs('app', level='ERROR'):
            r_out = self.client.post('/api/auth/logout', headers={'X-CSRF-Token': csrf_autenticado})
        self.assertEqual(r_out.status_code, 200)
        self.assertEqual(self.client.get('/api/auth/me').status_code, 401)

    def test_fluxo_esqueci_senha_e_token_uso_unico(self):
        headers = self._headers_csrf()
        # Resposta idêntica para e-mail existente e inexistente (anti-enumeração)
        r_existe = self.client.post(
            '/api/auth/esqueci-senha',
            json={'email': 'admin@fluens.local'},
            headers=headers,
        )
        r_nao_existe = self.client.post(
            '/api/auth/esqueci-senha',
            json={'email': 'fantasma@fluens.local'},
            headers=headers,
        )
        self.assertEqual(r_existe.status_code, 200)
        self.assertEqual(r_nao_existe.status_code, 200)
        self.assertEqual(r_existe.get_json()['mensagem'], r_nao_existe.get_json()['mensagem'])

        # Sessão antiga aberta antes da redefinição deve cair após a troca de senha
        cliente_antigo = app.test_client()
        h_antigo = self._headers_csrf(client=cliente_antigo)
        self.assertEqual(
            cliente_antigo.post(
                '/api/auth/login',
                json={'email': 'admin@fluens.local', 'senha': 'Admin@123'},
                headers=h_antigo,
            ).status_code,
            200,
        )
        self.assertEqual(cliente_antigo.get('/api/auth/me').status_code, 200)

        with app.app_context():
            admin = Usuario.query.filter_by(email='admin@fluens.local').first()
            token = gerar_token_redefinicao(admin)

        self.assertEqual(self.client.get(f'/redefinir-senha/{token}').status_code, 200)

        r_reset = self.client.post(
            '/api/auth/redefinir-senha',
            json={'token': token, 'nova_senha': 'NovaSenha456', 'confirmar_senha': 'NovaSenha456'},
            headers=headers,
        )
        self.assertEqual(r_reset.status_code, 200)

        # Reuso do mesmo token falha (uso único via token_versao)
        r_reuso = self.client.post(
            '/api/auth/redefinir-senha',
            json={'token': token, 'nova_senha': 'OutraSenha789', 'confirmar_senha': 'OutraSenha789'},
            headers=headers,
        )
        self.assertEqual(r_reuso.status_code, 400)

        # Sessão anterior do outro cliente foi invalidada pelo incremento de token_versao
        self.assertEqual(cliente_antigo.get('/api/auth/me').status_code, 401)

        # Senha antiga falha e senha nova funciona
        self.assertEqual(
            self.client.post(
                '/api/auth/login',
                json={'email': 'admin@fluens.local', 'senha': 'Admin@123'},
                headers=headers,
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                '/api/auth/login',
                json={'email': 'admin@fluens.local', 'senha': 'NovaSenha456'},
                headers=headers,
            ).status_code,
            200,
        )

    def test_alterar_senha_autenticado_invalida_outras_sessoes(self):
        cli_a = app.test_client()
        cli_b = app.test_client()
        r_a = cli_a.post(
            '/api/auth/login',
            json={'email': 'admin@fluens.local', 'senha': 'Admin@123'},
            headers=self._headers_csrf(client=cli_a),
        )
        cli_b.post(
            '/api/auth/login',
            json={'email': 'admin@fluens.local', 'senha': 'Admin@123'},
            headers=self._headers_csrf(client=cli_b),
        )
        csrf_a = r_a.get_json()['csrf_token']

        # Senha atual errada rejeitada
        r_err = cli_a.post(
            '/api/auth/alterar-senha',
            json={'senha_atual': 'Errada123', 'nova_senha': 'NovaSenha999', 'confirmar_senha': 'NovaSenha999'},
            headers={'X-CSRF-Token': csrf_a},
        )
        self.assertEqual(r_err.status_code, 400)

        # Troca válida mantém cli_a autenticado e derruba cli_b
        r_ok = cli_a.post(
            '/api/auth/alterar-senha',
            json={'senha_atual': 'Admin@123', 'nova_senha': 'NovaSenha999', 'confirmar_senha': 'NovaSenha999'},
            headers={'X-CSRF-Token': csrf_a},
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(cli_a.get('/api/auth/me').status_code, 200)
        self.assertEqual(cli_b.get('/api/auth/me').status_code, 401)

    def test_rate_limit_bloqueia_forca_bruta_no_login_e_cadastro(self):
        app.config['RATELIMIT_ENABLED'] = True
        limpar_rate_limiters_auth()
        headers = self._headers_csrf()

        for _ in range(10):
            resp = self.client.post(
                '/api/auth/login',
                json={'email': 'admin@fluens.local', 'senha': 'Errada123'},
                headers=headers,
            )
            self.assertEqual(resp.status_code, 401)

        # 11ª tentativa bloqueada com 429 mesmo com senha correta
        bloqueado = self.client.post(
            '/api/auth/login',
            json={'email': 'admin@fluens.local', 'senha': 'Admin@123'},
            headers=headers,
        )
        self.assertEqual(bloqueado.status_code, 429)

        # Rate limit de cadastro por IP (máximo 5 em 10 min)
        for i in range(5):
            r_cad = self.client.post(
                '/api/auth/cadastro',
                json={'nome': f'User {i}', 'email': f'u{i}@fluens.local', 'senha': 'Senha123', 'confirmar_senha': 'Senha123'},
                headers=self._headers_csrf(),
            )
            self.assertEqual(r_cad.status_code, 201)

        r_cad_6 = self.client.post(
            '/api/auth/cadastro',
            json={'nome': 'User 6', 'email': 'u6@fluens.local', 'senha': 'Senha123', 'confirmar_senha': 'Senha123'},
            headers=self._headers_csrf(),
        )
        self.assertEqual(r_cad_6.status_code, 429)

    def test_decorator_admin_required_restringe_usuario_comum(self):
        # Sem login -> 401
        self.assertEqual(self.client.get('/api/_teste/admin-only').status_code, 401)

        # Usuário comum -> 403
        self.client.post(
            '/api/auth/cadastro',
            json={'nome': 'Operador', 'email': 'op@fluens.local', 'senha': 'Senha123', 'confirmar_senha': 'Senha123'},
            headers=self._headers_csrf(),
        )
        self.assertEqual(self.client.get('/api/_teste/admin-only').status_code, 403)

        # Admin -> 200
        self.client.post(
            '/api/auth/login',
            json={'email': 'admin@fluens.local', 'senha': 'Admin@123'},
            headers=self._headers_csrf(),
        )
        resp_admin = self.client.get('/api/_teste/admin-only')
        self.assertEqual(resp_admin.status_code, 200)
        self.assertTrue(resp_admin.get_json()['ok'])

    def test_esqueci_senha_dispara_email_transacional_para_conta_ativa(self):
        headers = self._headers_csrf()
        with patch('app.auth_service.enviar_email_transacional') as mock_envio:
            mock_envio.return_value = {'enviado': True, 'modo': 'simulacao', 'destinatario': 'admin@fluens.local'}
            resp = self.client.post(
                '/api/auth/esqueci-senha',
                json={'email': 'admin@fluens.local'},
                headers=headers,
            )
            self.assertEqual(resp.status_code, 200)
            mock_envio.assert_called_once()
            args = mock_envio.call_args[0]
            self.assertEqual(args[0], 'admin@fluens.local')
            self.assertIn('/redefinir-senha/', args[2])

    def test_reset_banco_referencia_preserva_usuarios_em_auth_db(self):
        resp = self.client.post(
            '/api/auth/cadastro',
            json={
                'nome': 'Analista Persistente',
                'email': 'persistente@fluens.local',
                'senha': 'Senha123',
                'confirmar_senha': 'Senha123',
            },
            headers=self._headers_csrf(),
        )
        self.assertEqual(resp.status_code, 201)

        # Recria o banco de referência ambiental (como init_db.py) e verifica que auth.db segue intacto
        garantir_banco_referencia(recriar=True, verboso=False)

        with app.app_context():
            encontrado = Usuario.query.filter_by(email='persistente@fluens.local').first()
            self.assertIsNotNone(encontrado)
            self.assertEqual(encontrado.nome, 'Analista Persistente')

        with sqlite3.connect(_TEMP_DB_PATH) as con_ref:
            tabelas_ref = {r[0] for r in con_ref.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        with sqlite3.connect(_TEMP_AUTH_PATH) as con_auth:
            tabelas_auth = {r[0] for r in con_auth.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}

        self.assertNotIn('usuarios', tabelas_ref)
        self.assertIn('pontos_coleta', tabelas_ref)
        self.assertEqual(tabelas_auth, {'usuarios'})

    def test_seed_nao_cria_admin_sem_credenciais_no_env(self):
        with patch.dict(os.environ, {'ADMIN_EMAIL': '', 'ADMIN_SENHA': ''}):
            garantir_banco_auth(recriar=True, verboso=False)
            with app.app_context():
                self.assertEqual(Usuario.query.count(), 0)

    def test_auth_db_pragmas_e_check_constraints(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        with app.app_context():
            engine_auth = db.engines['auth']
            with engine_auth.connect() as conn:
                jm = conn.execute(text('PRAGMA journal_mode')).scalar().lower()
                fk = conn.execute(text('PRAGMA foreign_keys')).scalar()
                sd = conn.execute(text('PRAGMA secure_delete')).scalar()
                bt = conn.execute(text('PRAGMA busy_timeout')).scalar()
                self.assertEqual(jm, 'wal')
                self.assertEqual(fk, 1)
                self.assertEqual(sd, 1)
                self.assertGreaterEqual(bt, 5000)

            # Restrição CHECK no banco impede gravar papel inválido mesmo fora do auth_service
            invalido = Usuario(nome='Teste', email='papel@fluens.local', papel='superadmin', ativo=True, token_versao=1)
            invalido.definir_senha('Senha123', invalidar_sessoes=False)
            db.session.add(invalido)
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

            # Restrição CHECK impede token_versao < 1
            versao_zero = Usuario(nome='Teste', email='v0@fluens.local', papel='usuario', ativo=True, token_versao=0)
            versao_zero.definir_senha('Senha123', invalidar_sessoes=False)
            db.session.add(versao_zero)
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

    def test_payloads_nao_string_e_crlf_rejeitados(self):
        self.assertEqual(url_destino_segura('/dashboard\r\nSet-Cookie: evil=1'), '/')
        self.assertEqual(url_destino_segura(12345), '/')

        headers = self._headers_csrf()
        r_cad = self.client.post(
            '/api/auth/cadastro',
            json={'nome': ['Lista'], 'email': 'ok@fluens.local', 'senha': 'Senha123', 'confirmar_senha': 'Senha123'},
            headers=headers,
        )
        self.assertEqual(r_cad.status_code, 400)

        r_login = self.client.post(
            '/api/auth/login',
            json={'email': ['admin@fluens.local'], 'senha': ['Admin@123']},
            headers=headers,
        )
        self.assertEqual(r_login.status_code, 401)

    def test_redefinir_senha_envia_no_referrer_e_cabecalhos_seguranca(self):
        with app.app_context():
            admin = Usuario.query.filter_by(email='admin@fluens.local').first()
            token = gerar_token_redefinicao(admin)

        r_get = self.client.get(f'/redefinir-senha/{token}')
        self.assertEqual(r_get.status_code, 200)
        self.assertEqual(r_get.headers.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(r_get.headers.get('X-Frame-Options'), 'DENY')
        self.assertEqual(r_get.headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertIn("script-src 'self'", r_get.headers.get('Content-Security-Policy', ''))
        self.assertIn('no-store', r_get.headers.get('Cache-Control', ''))

    def test_apis_internas_funcionam_apos_login(self):
        headers = self._headers_csrf()
        r_login = self.client.post(
            '/api/auth/login',
            json={'email': 'admin@fluens.local', 'senha': 'Admin@123'},
            headers=headers,
        )
        self.assertEqual(r_login.status_code, 200)

        for rota_api in ('/api/dashboard', '/api/tendencias', '/api/ia/status'):
            resp = self.client.get(rota_api)
            self.assertEqual(resp.status_code, 200, f"API {rota_api} deveria responder 200 após login")
            self.assertIn('no-store', resp.headers.get('Cache-Control', ''))


if __name__ == '__main__':
    unittest.main(verbosity=2)

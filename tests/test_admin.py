from datetime import datetime, timedelta, timezone
import sqlite3
import unittest

from tests._test_env import TEMP_AUTH_PATH
from app import app, db
from app.auth_routes import limpar_rate_limiters_auth
from app.models import LogAuditoria, Usuario
from app.seed import garantir_banco_auth, garantir_banco_referencia


class TestAdminBackend(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.config['TESTING'] = True
        app.config['RATELIMIT_ENABLED'] = False

    def setUp(self):
        app.config['RATELIMIT_ENABLED'] = False
        limpar_rate_limiters_auth()
        garantir_banco_referencia(recriar=True, verboso=False)
        garantir_banco_auth(recriar=True, verboso=False)
        self.admin_client = app.test_client()
        self.user_client = app.test_client()

    def _obter_csrf(self, client) -> str:
        resp = client.get('/api/auth/csrf')
        self.assertEqual(resp.status_code, 200)
        return resp.get_json()['csrf_token']

    def _headers_csrf(self, client, token: str | None = None) -> dict:
        return {'X-CSRF-Token': token or self._obter_csrf(client)}

    def _login(self, client, email: str, senha: str):
        token = self._obter_csrf(client)
        return client.post(
            '/api/auth/login',
            json={'email': email, 'senha': senha},
            headers=self._headers_csrf(client, token),
        )

    def _login_admin(self, client=None):
        cli = client or self.admin_client
        resp = self._login(cli, 'admin@fluens.local', 'Admin@123')
        self.assertEqual(resp.status_code, 200)
        return resp.get_json()['csrf_token']

    def _cadastrar_usuario(self, client, nome: str, email: str, senha: str = 'Operador@123'):
        token = self._obter_csrf(client)
        resp = client.post(
            '/api/auth/cadastro',
            json={
                'nome': nome,
                'email': email,
                'senha': senha,
                'confirmar_senha': senha,
            },
            headers=self._headers_csrf(client, token),
        )
        self.assertEqual(resp.status_code, 201)
        dados = resp.get_json()
        return dados['usuario'], dados['csrf_token']

    def test_acesso_admin_bloqueado_para_anonimo_e_usuario_comum(self):
        # Anônimo recebe redirecionamento em rotas HTML e 401 na API
        self.assertEqual(self.user_client.get('/admin/usuarios').status_code, 302)
        self.assertEqual(self.user_client.get('/admin/logs').status_code, 302)
        self.assertEqual(self.user_client.get('/api/admin/usuarios').status_code, 401)
        self.assertEqual(self.user_client.get('/api/admin/logs').status_code, 401)

        # Usuário comum autenticado recebe 403 em todas as rotas administrativas
        _, user_csrf = self._cadastrar_usuario(self.user_client, 'Analista Comum', 'analista@fluens.local')
        for rota in ('/admin/usuarios', '/admin/logs', '/api/admin/usuarios', '/api/admin/logs'):
            resp = self.user_client.get(rota)
            self.assertEqual(resp.status_code, 403, f"Rota {rota} deveria retornar 403 para usuário comum")

        resp_post = self.user_client.post(
            '/api/admin/usuarios',
            json={'nome': 'Intruso', 'email': 'intruso@fluens.local', 'senha': 'Senha@123'},
            headers=self._headers_csrf(self.user_client, user_csrf),
        )
        self.assertEqual(resp_post.status_code, 403)

        # Tentativas de acesso negado ficam registradas em logs_auditoria
        with app.app_context():
            negados = LogAuditoria.query.filter_by(acao='acesso_negado', categoria='seguranca').count()
            self.assertGreaterEqual(negados, 4)

    def test_sidebar_exibe_administracao_apenas_para_admin_e_respeita_permissoes(self):
        self._login_admin()
        html_admin = self.admin_client.get('/').get_data(as_text=True)
        self.assertIn('Administração', html_admin)
        self.assertIn('/admin/usuarios', html_admin)
        self.assertIn('/admin/logs', html_admin)

        usuario, _ = self._cadastrar_usuario(self.user_client, 'Operador Padrao', 'operador@fluens.local')
        html_user = self.user_client.get('/').get_data(as_text=True)
        self.assertNotIn('/admin/usuarios', html_user)
        self.assertNotIn('/admin/logs', html_user)
        self.assertIn('/tendencias', html_user)
        self.assertIn('/assistente-ia', html_user)

        # Admin remove permissões de tendências e IA do operador
        admin_csrf = self._obter_csrf(self.admin_client)
        resp_perm = self.admin_client.post(
            f"/api/admin/usuarios/{usuario['id']}/permissoes",
            json={
                'permissoes': {
                    'excel': True,
                    'pdf': False,
                    'dashboard': True,
                    'tendencias': False,
                    'ia': False,
                    'alertas': False,
                }
            },
            headers=self._headers_csrf(self.admin_client, admin_csrf),
        )
        self.assertEqual(resp_perm.status_code, 200)
        self.assertEqual(resp_perm.get_json()['usuario']['total_permissoes_ativas'], 2)

        # Links bloqueados somem do menu lateral e acesso direto retorna 403
        html_restrito = self.user_client.get('/').get_data(as_text=True)
        self.assertIn('/dashboard', html_restrito)
        self.assertNotIn('/importar-pdf', html_restrito)
        self.assertNotIn('/tendencias', html_restrito)
        self.assertNotIn('/assistente-ia', html_restrito)

        self.assertEqual(self.user_client.get('/dashboard').status_code, 200)
        self.assertEqual(self.user_client.get('/importar-pdf').status_code, 403)
        self.assertEqual(self.user_client.get('/tendencias').status_code, 403)
        self.assertEqual(self.user_client.get('/api/tendencias').status_code, 403)
        self.assertEqual(self.user_client.get('/assistente-ia').status_code, 403)
        self.assertEqual(self.user_client.get('/api/ia/status').status_code, 403)

    def test_login_redireciona_para_primeira_rota_permitida_quando_excel_bloqueado(self):
        admin_csrf = self._login_admin()
        resp_cria = self.admin_client.post(
            '/api/admin/usuarios',
            json={
                'nome': 'Leitor Dashboard',
                'email': 'dash@fluens.local',
                'senha': 'DashUser@123',
                'confirmar_senha': 'DashUser@123',
                'papel': 'usuario',
                'permissoes': {
                    'excel': False,
                    'pdf': False,
                    'dashboard': True,
                    'tendencias': False,
                    'ia': False,
                    'alertas': False,
                },
            },
            headers=self._headers_csrf(self.admin_client, admin_csrf),
        )
        self.assertEqual(resp_cria.status_code, 201)

        resp_login = self._login(self.user_client, 'dash@fluens.local', 'DashUser@123')
        self.assertEqual(resp_login.status_code, 200)
        self.assertEqual(resp_login.get_json()['redirect_url'], '/dashboard')
        resp_negado = self.user_client.get('/')
        self.assertEqual(resp_negado.status_code, 403)
        html_negado = resp_negado.get_data(as_text=True)
        self.assertIn('Voltar ao Início', html_negado)
        self.assertIn('href="/dashboard"', html_negado)
        self.assertEqual(self.user_client.get('/dashboard').status_code, 200)

        # Usuário não autenticado em página de erro recebe botões de login/cadastro
        anon = app.test_client()
        resp_404 = anon.get('/rota-inexistente')
        self.assertEqual(resp_404.status_code, 404)
        html_404 = resp_404.get_data(as_text=True)
        self.assertIn('Voltar ao Login', html_404)
        self.assertIn('href="/login"', html_404)
        self.assertIn('href="/cadastro"', html_404)

    def test_crud_usuarios_email_senha_permissoes_e_exclusao_com_auditoria(self):
        admin_csrf = self._login_admin()

        # Listagem inicial, ordenação alfabética e renderização HTML de /admin/usuarios
        resp_list = self.admin_client.get('/api/admin/usuarios')
        self.assertEqual(resp_list.status_code, 200)
        self.assertEqual(resp_list.get_json()['kpis']['admins'], 1)
        resp_html_usuarios = self.admin_client.get('/admin/usuarios')
        self.assertEqual(resp_html_usuarios.status_code, 200)
        html_usuarios = resp_html_usuarios.get_data(as_text=True)
        for marcador in (
            'busca-usuarios',
            'filtro-ordem-usuarios',
            'data-alpha-letter="A"',
            'lucide-eye',
            'lucide-key-round',
            'lucide-trash',
            'modal-ficha-usuario',
            'modal-permissoes-usuario',
            'modal-excluir-usuario',
            'admin_usuarios.js',
        ):
            self.assertIn(marcador, html_usuarios)
        self.assertEqual(self.admin_client.get('/admin/logs').status_code, 200)

        # Criação de usuário com duplicidade e senha fraca barradas
        resp_fraca = self.admin_client.post(
            '/api/admin/usuarios',
            json={'nome': 'Teste', 'email': 'novo@fluens.local', 'senha': '123'},
            headers=self._headers_csrf(self.admin_client, admin_csrf),
        )
        self.assertEqual(resp_fraca.status_code, 400)

        resp_ok = self.admin_client.post(
            '/api/admin/usuarios',
            json={
                'nome': 'Camila Ambiental',
                'email': 'camila@fluens.local',
                'senha': 'Camila@123',
                'confirmar_senha': 'Camila@123',
                'papel': 'usuario',
            },
            headers=self._headers_csrf(self.admin_client, admin_csrf),
        )
        self.assertEqual(resp_ok.status_code, 201)
        camila_id = resp_ok.get_json()['usuario']['id']

        resp_dup = self.admin_client.post(
            '/api/admin/usuarios',
            json={'nome': 'Outra', 'email': 'CAMILA@fluens.local', 'senha': 'Camila@123'},
            headers=self._headers_csrf(self.admin_client, admin_csrf),
        )
        self.assertEqual(resp_dup.status_code, 409)

        # Camila faz login
        self.assertEqual(self._login(self.user_client, 'camila@fluens.local', 'Camila@123').status_code, 200)
        self.assertEqual(self.user_client.get('/api/auth/me').status_code, 200)

        # Admin altera e-mail de Camila -> sessão antiga dela é invalidada por token_versao
        resp_edit = self.admin_client.post(
            f'/api/admin/usuarios/{camila_id}/editar',
            json={'nome': 'Camila Souza', 'email': 'camila.souza@fluens.local'},
            headers=self._headers_csrf(self.admin_client, admin_csrf),
        )
        self.assertEqual(resp_edit.status_code, 200)
        self.assertEqual(resp_edit.get_json()['usuario']['email'], 'camila.souza@fluens.local')
        self.assertEqual(self.user_client.get('/api/auth/me').status_code, 401)

        # Camila entra com o novo e-mail
        self.assertEqual(self._login(self.user_client, 'camila.souza@fluens.local', 'Camila@123').status_code, 200)

        # Admin redefine senha -> senha antiga falha, sessão antiga cai, nova senha entra
        resp_senha = self.admin_client.post(
            f'/api/admin/usuarios/{camila_id}/senha',
            json={'nova_senha': 'NovaCamila@456', 'confirmar_senha': 'NovaCamila@456'},
            headers=self._headers_csrf(self.admin_client, admin_csrf),
        )
        self.assertEqual(resp_senha.status_code, 200)
        self.assertEqual(self.user_client.get('/api/auth/me').status_code, 401)
        self.assertEqual(self._login(self.user_client, 'camila.souza@fluens.local', 'Camila@123').status_code, 401)
        self.assertEqual(self._login(self.user_client, 'camila.souza@fluens.local', 'NovaCamila@456').status_code, 200)

        # Admin desativa conta -> sessão cai e login bloqueia com 403
        resp_inativar = self.admin_client.post(
            f'/api/admin/usuarios/{camila_id}/editar',
            json={'ativo': False},
            headers=self._headers_csrf(self.admin_client, admin_csrf),
        )
        self.assertEqual(resp_inativar.status_code, 200)
        self.assertEqual(self.user_client.get('/api/auth/me').status_code, 401)
        self.assertEqual(self._login(self.user_client, 'camila.souza@fluens.local', 'NovaCamila@456').status_code, 403)

        # Admin exclui conta -> conta some, mas logs antigos dela permanecem preservados com usuario_id=NULL
        resp_del = self.admin_client.post(
            f'/api/admin/usuarios/{camila_id}/excluir',
            json={},
            headers=self._headers_csrf(self.admin_client, admin_csrf),
        )
        self.assertEqual(resp_del.status_code, 200)

        with app.app_context():
            self.assertIsNone(db.session.get(Usuario, camila_id))
            logs_camila = LogAuditoria.query.filter(
                LogAuditoria.usuario_email.in_(['camila@fluens.local', 'camila.souza@fluens.local'])
            ).all()
            self.assertGreaterEqual(len(logs_camila), 2)
            for log in logs_camila:
                self.assertIsNone(log.usuario_id)

    def test_protecoes_contra_autobloqueio_e_remocao_do_ultimo_admin(self):
        admin_csrf = self._login_admin()
        with app.app_context():
            admin_id = Usuario.query.filter_by(email='admin@fluens.local').first().id

        # Admin não pode rebaixar, desativar, restringir permissões ou excluir a si mesmo
        self.assertEqual(
            self.admin_client.post(
                f'/api/admin/usuarios/{admin_id}/editar',
                json={'papel': 'usuario'},
                headers=self._headers_csrf(self.admin_client, admin_csrf),
            ).status_code,
            400,
        )
        self.assertEqual(
            self.admin_client.post(
                f'/api/admin/usuarios/{admin_id}/editar',
                json={'ativo': False},
                headers=self._headers_csrf(self.admin_client, admin_csrf),
            ).status_code,
            400,
        )
        self.assertEqual(
            self.admin_client.post(
                f'/api/admin/usuarios/{admin_id}/permissoes',
                json={'permissoes': {'excel': False}},
                headers=self._headers_csrf(self.admin_client, admin_csrf),
            ).status_code,
            400,
        )
        self.assertEqual(
            self.admin_client.post(
                f'/api/admin/usuarios/{admin_id}/excluir',
                json={},
                headers=self._headers_csrf(self.admin_client, admin_csrf),
            ).status_code,
            400,
        )

        # Mesmo com CSRF ausente, POST administrativo é barrado com 403
        self.assertEqual(
            self.admin_client.post(f'/api/admin/usuarios/{admin_id}/excluir', json={}).status_code,
            403,
        )

    def test_filtros_paginacao_logs_e_restricao_check_categoria_no_sqlite(self):
        admin_csrf = self._login_admin()
        self._login(self.user_client, 'inexistente@fluens.local', 'SenhaErrada@1')
        self.admin_client.post(
            '/api/admin/usuarios',
            json={'nome': 'Lucas_Monitor', 'email': 'lucas_monitor@fluens.local', 'senha': 'Lucas@123'},
            headers=self._headers_csrf(self.admin_client, admin_csrf),
        )

        # Filtro por categoria (login_sucesso em 'auth', login_falha em 'seguranca') e busca com '_' literal
        resp_auth = self.admin_client.get('/api/admin/logs?categoria=auth')
        self.assertEqual(resp_auth.status_code, 200)
        dados_auth = resp_auth.get_json()
        self.assertGreaterEqual(dados_auth['kpis']['auth'], 1)
        self.assertGreaterEqual(dados_auth['kpis']['seguranca'], 1)
        self.assertTrue(all(item['categoria'] == 'auth' for item in dados_auth['logs']))

        resp_busca = self.admin_client.get('/api/admin/logs?categoria=admin&busca=lucas_monitor')
        self.assertEqual(resp_busca.status_code, 200)
        self.assertEqual(resp_busca.get_json()['paginacao']['total'], 1)

        # Confere constraint CHECK de categoria diretamente em auth.db
        conn = sqlite3.connect(TEMP_AUTH_PATH)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO logs_auditoria (usuario_email, usuario_nome, categoria, acao, detalhes, ip, rota, criado_em) "
                    "VALUES ('x@x.com', 'X', 'invalida', 'teste', '', '', '/', datetime('now'))"
                )
        finally:
            conn.close()

    def test_paginacao_usuarios_limite_20_por_pagina(self):
        self._login_admin()
        with app.app_context():
            for idx in range(1, 22):
                u = Usuario(
                    nome=f"Operador {idx:02d}",
                    email=f"op{idx:02d}@fluens.local",
                    papel='usuario',
                    ativo=True,
                    token_versao=1,
                )
                u.definir_senha('SenhaOp@123', invalidar_sessoes=False)
                db.session.add(u)
            db.session.commit()

        # Total: 22 contas (1 admin + 21 operadores) -> 2 páginas com limite de 20
        r_p1 = self.admin_client.get('/api/admin/usuarios?pagina=1&por_pagina=20')
        self.assertEqual(r_p1.status_code, 200)
        d_p1 = r_p1.get_json()
        self.assertEqual(len(d_p1['usuarios']), 20)
        self.assertEqual(d_p1['paginacao'], {'pagina': 1, 'por_pagina': 20, 'total': 22, 'total_paginas': 2})

        r_p2 = self.admin_client.get('/api/admin/usuarios?pagina=2&por_pagina=20')
        self.assertEqual(r_p2.status_code, 200)
        d_p2 = r_p2.get_json()
        self.assertEqual(len(d_p2['usuarios']), 2)
        self.assertEqual(d_p2['paginacao']['pagina'], 2)

        html = self.admin_client.get('/admin/usuarios').get_data(as_text=True)
        self.assertIn('usuarios-paginacao-bar', html)
        self.assertEqual(html.count('data-user-row-id='), 20)

    def test_blindagem_json_malformado_e_redirecionamento_next_sem_permissao(self):
        admin_csrf = self._login_admin()

        # Payloads JSON que não são objeto (lista ou string) não devem causar HTTP 500
        for rota in ('/api/admin/usuarios', '/api/ia/perguntar', '/api/alertas/enviar'):
            resp_lista = self.admin_client.post(
                rota,
                data='["nao-e-objeto"]',
                content_type='application/json',
                headers=self._headers_csrf(self.admin_client, admin_csrf),
            )
            self.assertEqual(resp_lista.status_code, 400, f"Rota {rota} deveria retornar 400 para lista JSON")

        # Pergunta não-string na IA retorna 400 em vez de 500
        resp_ia = self.admin_client.post(
            '/api/ia/perguntar',
            json={'pergunta': ['lista'], 'codigo_laudo': 123},
            headers=self._headers_csrf(self.admin_client, admin_csrf),
        )
        self.assertEqual(resp_ia.status_code, 400)

        # Senha atual gigantesca (>128 chars) ou tipo inválido em alterar-senha retorna 400 sem 500
        resp_pwd = self.admin_client.post(
            '/api/auth/alterar-senha',
            json={'senha_atual': 'A' * 300, 'nova_senha': 'NovaSenha@123'},
            headers=self._headers_csrf(self.admin_client, admin_csrf),
        )
        self.assertEqual(resp_pwd.status_code, 400)

        # Usuário comum sem permissão em '/' e sem acesso admin com ?next=/admin/usuarios cai no destino permitido
        resp_cria = self.admin_client.post(
            '/api/admin/usuarios',
            json={
                'nome': 'Leitor Restrito',
                'email': 'restrito@fluens.local',
                'senha': 'Restrito@123',
                'papel': 'usuario',
                'permissoes': {'excel': False, 'pdf': False, 'dashboard': True, 'tendencias': False, 'ia': False, 'alertas': False},
            },
            headers=self._headers_csrf(self.admin_client, admin_csrf),
        )
        self.assertEqual(resp_cria.status_code, 201)

        user_csrf = self._obter_csrf(self.user_client)
        resp_login = self.user_client.post(
            '/api/auth/login',
            json={'email': 'restrito@fluens.local', 'senha': 'Restrito@123', 'next': '/admin/usuarios'},
            headers=self._headers_csrf(self.user_client, user_csrf),
        )
        self.assertEqual(resp_login.status_code, 200)
        self.assertEqual(resp_login.get_json()['redirect_url'], '/dashboard')

        # Usuário já logado sem acesso a '/' visitando /cadastro redireciona para /dashboard
        resp_cad = self.user_client.get('/cadastro')
        self.assertEqual(resp_cad.status_code, 302)
        self.assertTrue(resp_cad.headers.get('Location', '').endswith('/dashboard'))

    def test_tela_logs_retencao_7_dias_busca_acao_e_paginacao(self):
        self._login_admin()

        with app.app_context():
            agora_naive = datetime.now(timezone.utc).replace(tzinfo=None)
            log_antigo = LogAuditoria(
                usuario_email='antigo@fluens.local',
                usuario_nome='Usuario Antigo',
                categoria='operacao',
                acao='ia_pergunta',
                detalhes='Consulta antiga com mais de 7 dias.',
                ip='127.0.0.1',
                rota='/api/ia/perguntar',
                criado_em=agora_naive - timedelta(days=8),
            )
            log_ia = LogAuditoria(
                usuario_email='user1@fluens.local',
                usuario_nome='user1',
                categoria='operacao',
                acao='ia_pergunta',
                detalhes='Consultou Assistente IA (escopo=todas).',
                ip='127.0.0.1',
                rota='/api/ia/perguntar',
                criado_em=agora_naive - timedelta(hours=2),
            )
            db.session.add_all([log_antigo, log_ia])
            db.session.commit()

        # Ao consultar /api/admin/logs, registro com 8 dias é removido automaticamente
        resp_api = self.admin_client.get('/api/admin/logs?busca=Assistente%20IA')
        self.assertEqual(resp_api.status_code, 200)
        dados = resp_api.get_json()
        self.assertEqual(dados['retencao_dias'], 7)
        self.assertEqual(dados['paginacao']['por_pagina'], 20)
        self.assertEqual(dados['paginacao']['total'], 1)
        self.assertEqual(dados['logs'][0]['usuario_nome'], 'user1')
        self.assertEqual(dados['logs'][0]['acao_rotulo'], 'Usou o Assistente IA')
        self.assertTrue(dados['logs'][0]['criado_em'].endswith('Z'))

        with app.app_context():
            self.assertIsNone(LogAuditoria.query.filter_by(usuario_email='antigo@fluens.local').first())

        # Tela HTML /admin/logs renderiza busca, filtros, paginação e script externo
        resp_html = self.admin_client.get('/admin/logs')
        self.assertEqual(resp_html.status_code, 200)
        html = resp_html.get_data(as_text=True)
        for marcador in (
            'busca-logs',
            'filtro-categoria-logs',
            'filtro-usuario-logs',
            'logs-paginacao-bar',
            'Retenção: 7 dias',
            'Usou o Assistente IA',
            'admin_logs.js',
        ):
            self.assertIn(marcador, html)


if __name__ == '__main__':
    unittest.main()

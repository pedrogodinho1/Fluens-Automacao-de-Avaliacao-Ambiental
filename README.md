# Fluens - Sistema de avaliação ambiental

O Fluens automatiza a análise de laudos laboratoriais de efluentes industriais e avalia o impacto no corpo receptor (Rio Piracicaba, Classe 2).

## Por que a aplicação existe

Acompanhar mensalmente uma Estação de Tratamento de Efluentes (ETE) exige cruzar dezenas de parâmetros físico-químicos contra legislações federais e estaduais que têm limites diferentes para a mesma substância. Conferir isso na mão em planilhas ou PDFs toma tempo e abre margem para erro de interpretação normativa.

O Fluens substitui essa conferência manual. Basta enviar a planilha Excel ou o laudo laboratorial em PDF para que o sistema extraia os resultados, aplique a norma mais restritiva, calcule a eficiência de remoção da ETE, avalie o impacto no rio e gere o relatório técnico em PDF.

## Pontos de monitoramento (P1 a P4)

O monitoramento acompanha quatro pontos fixos de coleta ao longo do tratamento e do lançamento:

| Ponto | Nome | Matriz | Finalidade |
| --- | --- | --- | --- |
| P1 | Efluente Bruto (Entrada da ETE) | Efluente Líquido | Referência de carga poluidora antes do tratamento para o cálculo de eficiência da estação. |
| P2 | Efluente Tratado (Saída da ETE) | Efluente Líquido | Ponto de lançamento após tratamento. Validado contra os limites legais de emissão e comparado com P1 para medir a remoção. |
| P3 | Rio à Montante | Água Superficial | Condição natural do Rio Piracicaba antes do ponto de descarte da ETE. |
| P4 | Rio à Jusante | Água Superficial | Qualidade da água após a mistura do efluente tratado. Comparado com P3 e com os padrões da Classe 2 para investigar possíveis impactos. |

## Regras ambientais e legislações aplicadas

O banco de referência local (`instance/monitoramento.db`) guarda os 4 pontos de coleta, 3 normas ambientais e 22 parâmetros regulamentados com sinônimos e símbolos químicos:

- Em P2 (efluente tratado), cada medição passa pela Resolução CONAMA 430/2011 (Art. 16) e pelo Decreto Estadual SP 8.468/1976 (Art. 18) ao mesmo tempo. Quando as duas normas divergem, vale o limite mais rigoroso. No Cianeto Total, por exemplo, o sistema aplica `0,20 mg/L` do Decreto SP em vez de `1,00 mg/L` do CONAMA 430.
- A eficiência de remoção da ETE (P1 vs P2) usa `((P1 - P2) / P1) * 100` para parâmetros de carga (`DBO5,20`, `DQO` e `SST`). Para `DBO5,20`, verifica a remoção mínima de `>= 60%` (CONAMA 430/2011) e o teto de concentração `<= 60,0 mg/L` (Decreto SP 8.468/1976).
- No Rio Piracicaba (P3 vs P4), P4 é confrontado com os limites mínimos e máximos da Resolução CONAMA 357/2005 (Água Doce Classe 2). O sistema também acompanha variação térmica `>= 3,0 °C` na zona de mistura e sinaliza atenção quando há aumento igual ou superior a `20%` entre montante e jusante.

## Funcionalidades

- Importação de planilhas Excel (`.xlsx`) com `pandas` e `openpyxl`, reconhecendo variações de colunas e sinônimos, números no padrão brasileiro (`1.200,50`), limites de quantificação (`< LQ`), datas `DD/MM/YYYY` e arquivos com várias campanhas mensais.
- Leitura de laudos PDF com `pypdf`, compatível com laudos laboratoriais de qualquer número de páginas e com relatórios PDF exportados pelo próprio sistema, avisando quando o arquivo é escaneado sem texto selecionável.
- Dashboard Ambiental com 4 cartões de KPI, filtros por campanha e parâmetro via `/api/dashboard`, 5 gráficos em `Chart.js` (conformidade em P2, eficiência histórica da ETE, comparativo P3 vs P4 no Rio Piracicaba, série histórica do parâmetro selecionado e ranking de não conformidades), listas de alertas e tabela filtrável.
- Parecer técnico na web (`/relatorio/<codigo_laudo>`) e exportação do laudo em PDF gerada em memória com `xhtml2pdf`, sem gravar arquivos temporários em disco.
- Parecer preliminar automático (individual ou consolidado multi-campanha) com classificação geral, síntese, análise de P2, eficiência da ETE, avaliação do Rio Piracicaba, plano de ação por parâmetro violado, download `.txt` (`/relatorio/<codigo_laudo>/parecer-txt`) e endpoint JSON (`/api/relatorio/<codigo_laudo>/parecer`).
- Alertas por e-mail com pré-visualização HTML (`/relatorio/<codigo_laudo>/alerta-preview`), anexo opcional do PDF, envio manual, API JSON (`/api/alertas/enviar`) e disparo automático em segundo plano após importação (`ALERTA_EMAIL_AUTO=true`). Aceita SMTP (STARTTLS/SSL), Resend API e Brevo API (HTTPS), com fallback para Modo Simulação se não houver credenciais no `.env`.
- Assistente IA (`/assistente-ia`) compatível com Google Gemini (com fallback e cooldown em erros `503`/`429`), Groq AI e OpenAI via HTTPS nativo. Traz chat conectado aos laudos da sessão (`/api/ia/perguntar`), diagnóstico executivo consolidado (`/api/ia/diagnostico`) e narrativa complementar do parecer (`/relatorio/<codigo_laudo>/parecer-ia`).
- Tendências históricas e previsões (`/tendencias`) com regressão linear (OLS), coeficiente R², projeções de +1, +3 ou +6 meses com faixa de predição (~80%), 3 gráficos em `Chart.js` via `/api/tendencias` (Efluente P2, Eficiência da ETE e Rio Piracicaba P4) e Radar de Risco Preditivo.
- Armazenamento de campanhas em memória isolado por sessão de navegador, com trava concorrente, limite LRU e expiração após 6 horas de inatividade. O SQLite fica restrito às tabelas de referência legal e se inicializa sozinho na primeira execução.
- Camada de segurança com CSRF em formulários e rotas `POST`, rate limit por sessão nas rotas de IA e e-mail, proteção contra SMTP Header Injection e delimitação contra prompt injection, validação de arquivo por assinatura (Magic Bytes) com proteção contra zip-bomb, path traversal e XXE em `.xlsx`, limites anti-DoS nos parsers, bloqueio anti-SSRF/LFI na geração de PDF (`xhtml2pdf`), limite de upload de 16 MB com HTTP 413, cabeçalhos HTTP de segurança (`Content-Security-Policy` com `script-src` sem `'unsafe-inline'`, `Cache-Control: no-store`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy` e `HSTS` sob HTTPS), cookies `HttpOnly`/`SameSite=Lax`, página de erro (`erro.html`) para `HTTPException` e 500 e layout responsivo.

## Tecnologias

- Back-end: Python 3.14, Flask, Flask-SQLAlchemy, SQLAlchemy e python-dotenv
- Banco de referência: SQLite (`instance/monitoramento.db`)
- Processamento de dados e documentos: pandas, openpyxl, pypdf e xhtml2pdf
- Front-end: HTML5, Jinja2, Tailwind CSS v4 (compilado via Tailwind CLI), CSS customizado, Vanilla JS, Chart.js e ícones Lucide SVG

## Estrutura do projeto

```text
fluens/
├── app/
│   ├── __init__.py                   # Inicialização do Flask, dotenv, limite de upload, SQLAlchemy e blueprints
│   ├── alertas_routes.py             # Blueprint de rotas e API JSON dos alertas por e-mail e pré-visualização
│   ├── email_alerts.py               # Serviço de alertas por e-mail (SMTP, Resend, Brevo, Simulação e anexo PDF)
│   ├── ia_routes.py                  # Blueprint da aba Assistente IA e endpoints JSON (chat e diagnóstico)
│   ├── ia_service.py                 # Integração multi-provedor de IA (Gemini com fallback/cooldown, Groq e OpenAI)
│   ├── models.py                     # Modelos relacionais de referência (pontos, legislações e limites legais)
│   ├── parecer_routes.py             # Blueprint do parecer preliminar automático (download .txt, IA e API JSON)
│   ├── parecer_service.py            # Motor técnico de parecer preliminar, plano de ação e narrativa complementar
│   ├── routes.py                     # Rotas web, API JSON, proteção CSRF, CSP, magic bytes e handlers de erro
│   ├── seed.py                       # Carga inicial e auto-inicialização das tabelas de referência
│   ├── services.py                   # Regras ambientais, sessão isolada com TTL, parsers Excel/PDF e gerador PDF
│   ├── tendencias_routes.py          # Blueprint da aba Tendências Históricas e Previsões (/tendencias e API JSON)
│   ├── tendencias_service.py         # Regressão linear (OLS), faixas de predição e Radar de Risco Preditivo
│   ├── utils.py                      # Utilitários compartilhados (sessão LRU/TTL, rate limiter, env, logger e formatação)
│   ├── static/
│   │   ├── css/
│   │   │   ├── input.css             # Entrada do Tailwind CSS CLI (tema Fluens e diretórios monitorados)
│   │   │   ├── style.css             # Design system, grade blueprint, sidebar, spinner e regras responsivas
│   │   │   └── tailwind.css          # Folha compilada e minificada pelo Tailwind CLI
│   │   ├── images/
│   │   │   ├── fluens-logo.png      # Logotipo principal da aplicação e favicon
│   │   │   └── tubo-ensaio.png       # Ilustração exibida na página de erro
│   │   └── js/
│   │       ├── app.js                # Sidebar, dropzones, filtros de tabela, alertas e loader
│   │       ├── assistente_ia.js      # Chat e diagnóstico executivo do Assistente IA
│   │       ├── dashboard.js          # Filtros via API JSON e gráficos Chart.js do Dashboard
│   │       ├── loader-init.js        # Restaura e limpa o overlay de carregamento sem scripts inline
│   │       ├── sidebar-init.js       # Restaura estado recolhido da sidebar sem flash visual
│   │       └── tendencias.js         # Filtros e gráficos Chart.js de tendências e previsões
│   └── templates/
│       ├── _alerta_email_panel.html  # Partial do painel de disparo e pré-visualização de alertas por e-mail
│       ├── _head_assets.html         # Partial compartilhado de favicon, fontes e Tailwind CSS compilado
│       ├── _historico_laudos.html    # Partial compartilhado da tabela de campanhas carregadas na sessão
│       ├── _parecer_preliminar.html  # Partial do card de parecer preliminar automático e plano de ação
│       ├── _relatorio_macros.html    # Macros Jinja2 de badges e tabelas do parecer técnico
│       ├── assistente_ia.html        # Aba Assistente IA Ambiental
│       ├── base.html                 # Layout base com menu lateral responsivo (sidebar) e rodapé
│       ├── index.html                # Aba Relatório de Excel
│       ├── importar_pdf.html         # Aba Leitor de PDF
│       ├── dashboard.html            # Aba Dashboard Ambiental
│       ├── email_alerta.html         # Template HTML dos e-mails de alerta ambiental
│       ├── relatorio.html            # Parecer técnico detalhado
│       ├── relatorio_pdf.html        # Template A4 para exportação em PDF
│       ├── tendencias.html           # Aba Tendências Históricas, Previsões e Radar de Risco Preditivo
│       └── erro.html                 # Página de erro HTTP (400, 404, 500, etc.)
├── context/
│   └── DEV-INSTRUCTIONS.md           # Diretrizes técnicas e arquitetura do projeto
├── instance/
│   └── monitoramento.db              # Banco SQLite gerado localmente pelo init_db.py
├── skills/
│   ├── SKILL.md                      # Diretrizes de revisão de texto (Humanizer)
│   └── front-skill.md                # Identidade visual e padrões de front-end do Fluens
├── .env.example                      # Modelo de variáveis de ambiente (Flask, Alertas por E-mail e IA)
├── .gitattributes                    # Padronização de finais de linha (LF/CRLF) e arquivos binários
├── iniciar.bat                       # Atalho Windows para criar .venv, instalar dependências, iniciar DB e abrir o site
├── init_db.py                        # Script de criação e carga inicial das normas e limites legais
├── package.json                      # Scripts npm e dependências de desenvolvimento do Tailwind CLI
├── package-lock.json                 # Trava de versões dos pacotes Node do Tailwind CLI
├── run.py                            # Ponto de entrada do servidor Flask
└── requirements.txt                  # Dependências Python do projeto
```

## Como executar localmente

### Pré-requisitos
- Python 3.10 ou superior
- Node.js 20 ou superior (apenas para recompilar o Tailwind CSS ao alterar templates ou estilos; o arquivo `app/static/css/tailwind.css` já vai compilado no repositório)

### Inicialização rápida no Windows

Para subir a aplicação automaticamente (criação de `.venv`, instalação de dependências, inicialização do banco e abertura do navegador), execute `iniciar.bat` na raiz do projeto.

### Passo a passo (Windows PowerShell)

1. Crie e ative o ambiente virtual:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

2. Instale as dependências:
   ```powershell
   pip install -r requirements.txt
   ```

3. Inicialize o banco de referência com os pontos P1 a P4, legislações e 22 limites legais:
   ```powershell
   python init_db.py
   ```

4. Inicie o servidor:
   ```powershell
   python run.py
   ```

5. Acesse `http://127.0.0.1:5000` no navegador.

### Compilação do Tailwind CSS

Se você alterar classes utilitárias nos templates HTML ou nos arquivos JS, instale as dependências Node e rode o Tailwind CLI:

```powershell
npm install
npm run css:build
```

Para recompilar automaticamente durante a edição:

```powershell
npm run css:watch
```

### Variáveis de ambiente opcionais (`.env`)

Crie um arquivo `.env` na raiz (ignorado pelo Git, usando `.env.example` como base) para ajustar o ambiente, ativar o envio real de e-mails ou ligar o Assistente IA:

```env
SECRET_KEY=sua-chave-secreta-aqui
FLASK_DEBUG=true
SESSION_COOKIE_SECURE=false

# Alertas por E-mail (auto | smtp | resend | brevo | simulacao)
EMAIL_PROVIDER=auto
ALERTA_EMAIL_REMETENTE=seu-email@gmail.com
ALERTA_EMAIL_DESTINATARIOS=destino@empresa.com
ALERTA_EMAIL_AUTO=false
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=seu-email@gmail.com
SMTP_PASSWORD=sua-senha-de-app

# Inteligência Artificial (auto | gemini | groq | openai)
IA_PROVIDER=auto
GEMINI_API_KEY=sua-chave-gemini
GEMINI_MODEL=gemini-4-hydrogen
```

## Licença

Licenciado sob a licença MIT. Veja [LICENSE](LICENSE).

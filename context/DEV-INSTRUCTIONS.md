# Instruções de desenvolvimento - Fluens

Referência técnica, arquitetura e padrões do Fluens, sistema de automação da avaliação de efluentes e impacto no Rio Piracicaba.

## 1. Visão geral e objetivo

O Fluens substitui a conferência manual de laudos ambientais. Ele processa os resultados laboratoriais das campanhas mensais de monitoramento de efluentes industriais e avalia o impacto do lançamento no corpo receptor (Rio Piracicaba, Classe 2).

### Amostras monitoradas
- P1 (Efluente Bruto): entrada da Estação de Tratamento de Efluentes (ETE).
- P2 (Efluente Tratado): ponto de lançamento após tratamento na ETE.
- P3 (Rio à Montante): ponto de referência no Rio Piracicaba antes do descarte da ETE.
- P4 (Rio à Jusante): ponto de monitoramento no Rio Piracicaba após a mistura do efluente.

## 2. Stack e dependências

- Linguagem: Python 3.14
- Framework web: Flask (rotas principais em `app/routes.py` e blueprints para Alertas, Parecer, IA e Tendências)
- ORM, banco de referência e sessão: Flask-SQLAlchemy com SQLite (`instance/monitoramento.db`) para normas, pontos de coleta e limites legais; armazenamento em memória isolado por sessão (`SessaoStoreLRU` em `app/utils.py`) com limite LRU e TTL de 6 horas para campanhas importadas, chat de IA e cache de pareceres (zerado ao reiniciar o servidor)
- Planilhas: pandas e openpyxl
- Leitura de PDF: pypdf (7.1.1)
- Geração de PDF: xhtml2pdf
- Front-end: HTML5, Jinja2, Tailwind CSS v4 compilado via Tailwind CLI (Node.js), CSS customizado e Chart.js
- Tipografia: Inter (sans-serif) e JetBrains Mono (código e métricas)

## 3. Identidade visual e interface

Paleta de cores:
- Cor primária: `#0284C7` (Azul Fluens)
- Hover de botões primários: `#0369A1`
- Fundo selecionado: `#f0f9ff` / `rgba(2, 132, 199, 0.05)`
- Bordas de destaque: `rgba(2, 132, 199, 0.2)`

Layout:
- Fundo `#fafbfc` com grade blueprint (`blueprint-grid`).
- Logotipo próprio (`app/static/images/fluens-logo.png`) usado na sidebar, na barra mobile e como favicon.
- Menu lateral responsivo (sidebar fixa e recolhível no desktop, drawer no mobile) dividido em Ingestão de Dados (Relatório de Excel, Leitor de PDF) e Análise Ambiental (Dashboard Ambiental, Tendências, Assistente IA).
- Ícones no padrão Lucide SVG.
- Gráficos do Dashboard Ambiental e de Tendências em Chart.js.

## 4. Estrutura do projeto

```text
fluens/
├── app/
│   ├── __init__.py                   # Inicialização do Flask, dotenv, limite de upload (16 MB), SQLAlchemy e blueprints
│   ├── alertas_routes.py             # Blueprint de rotas e API JSON dos alertas por e-mail e pré-visualização
│   ├── email_alerts.py               # Serviço de alertas por e-mail (SMTP, Resend, Brevo, Simulação e anexo PDF)
│   ├── ia_routes.py                  # Blueprint da aba Assistente IA e endpoints JSON (chat e diagnóstico)
│   ├── ia_service.py                 # Integração multi-provedor de IA (Gemini com fallback/cooldown, Groq e OpenAI)
│   ├── models.py                     # Modelos relacionais do banco SQLite
│   ├── parecer_routes.py             # Blueprint do parecer preliminar automático (download .txt, IA e API JSON)
│   ├── parecer_service.py            # Motor técnico de parecer preliminar, plano de ação e narrativa complementar
│   ├── routes.py                     # Rotas web (Excel, PDF, Dashboard, API JSON, exclusão, download e erros HTTP)
│   ├── seed.py                       # Carga inicial e auto-inicialização das tabelas de referência
│   ├── services.py                   # Regras de negócio, sessão em memória com TTL, parsers (Excel/PDF), dashboard e gerador PDF
│   ├── tendencias_routes.py          # Blueprint da aba Tendências Históricas e Previsões (/tendencias e API JSON)
│   ├── tendencias_service.py         # Regressão linear (OLS), intervalo de predição e Radar de Risco Preditivo
│   ├── utils.py                      # Utilitários compartilhados (sessão LRU/TTL, rate limiter, env, logger e formatação)
│   ├── static/
│   │   ├── css/
│   │   │   ├── input.css             # Entrada do Tailwind CSS CLI com tema Fluens e escopo de varredura
│   │   │   ├── style.css             # Design system, grade blueprint, sidebar, cards, tabelas e badges (@layer components)
│   │   │   └── tailwind.css          # Folha compilada e minificada pelo Tailwind CLI
│   │   ├── images/
│   │   │   ├── fluens-logo.png      # Logotipo principal da aplicação e favicon
│   │   │   └── tubo-ensaio.png       # Ilustração exibida na página de erro
│   │   └── js/
│   │       ├── app.js                # Sidebar, dropzones, filtros rápidos de tabela e feedback de envio
│   │       ├── assistente_ia.js      # Chat e diagnóstico executivo do Assistente IA
│   │       ├── dashboard.js          # Lógica do Dashboard Ambiental e gráficos Chart.js
│   │       ├── loader-init.js        # Controle inicial e limpeza do overlay de carregamento
│   │       ├── sidebar-init.js       # Restaura estado recolhido da sidebar sem flash visual
│   │       └── tendencias.js         # Filtros e gráficos Chart.js de tendências e previsões
│   └── templates/
│       ├── _alerta_email_panel.html  # Partial do painel de disparo e pré-visualização de alertas por e-mail
│       ├── _head_assets.html         # Partial compartilhado de favicon, fontes e Tailwind CSS compilado
│       ├── _historico_laudos.html    # Partial compartilhado do histórico de campanhas da sessão
│       ├── _parecer_preliminar.html  # Partial do parecer preliminar automático e plano de ação
│       ├── _relatorio_macros.html    # Macros Jinja2 de badges e tabelas do parecer técnico
│       ├── assistente_ia.html        # Aba Assistente IA Ambiental
│       ├── base.html                 # Layout base com menu lateral (sidebar) e rodapé centralizado
│       ├── index.html                # Página de upload e leitura de planilhas Excel
│       ├── importar_pdf.html         # Página de leitura automática de laudos PDF
│       ├── dashboard.html            # Dashboard Ambiental com KPIs, filtros e gráficos Chart.js
│       ├── email_alerta.html         # Template HTML dos e-mails de alerta ambiental
│       ├── relatorio.html            # Parecer técnico completo e conformidade ambiental
│       ├── relatorio_pdf.html        # Template A4 para geração do PDF de auditoria
│       ├── tendencias.html           # Aba Tendências Históricas, Previsões e Radar de Risco Preditivo
│       └── erro.html                 # Página de erro HTTP com exibição dinâmica do código
├── context/
│   └── DEV-INSTRUCTIONS.md           # Especificações e diretrizes técnicas
├── instance/
│   └── monitoramento.db              # Base SQLite local com tabelas de referência legal
├── skills/
│   ├── SKILL.md                      # Diretrizes de revisão de texto (Humanizer)
│   └── front-skill.md                # Identidade visual e padrões de front-end do Fluens
├── .env.example                      # Modelo de variáveis opcionais (Flask, Alertas por E-mail e IA)
├── .gitattributes                    # Normalização de finais de linha (LF/CRLF) e binários
├── iniciar.bat                       # Atalho Windows para criar .venv, instalar dependências e subir o servidor
├── init_db.py                        # Seed de pontos de coleta, legislações e 22 limites legais
├── package.json                      # Scripts npm (css:build e css:watch) e dependências do Tailwind CLI
├── package-lock.json                 # Trava de versões dos pacotes Node do Tailwind CLI
├── run.py                            # Ponto de entrada da aplicação Flask
└── requirements.txt                  # Dependências do projeto
```

## 5. Regras de negócio e cálculos ambientais

### A. Eficiência de remoção da ETE (P1 vs P2)
- Fórmula: `Eficiência (%) = ((P1 - P2) / P1) * 100`
- Parâmetros de carga:
  - DBO5,20 (Demanda Bioquímica de Oxigênio): remoção mínima de 60% pela CONAMA 430/2011 (Art. 16) e limite máximo de concentração de 60,0 mg/L pelo Decreto SP 8.468/1976 (Art. 18, que prevê alternativamente remoção mínima de 80%).
  - DQO (Demanda Química de Oxigênio): controle operacional da planta.
  - SST (Sólidos Suspensos Totais): controle de sedimentação e separação física.

### B. Conformidade do efluente tratado (norma mais restritiva)
Cada medição em P2 é comparada com a CONAMA 430/2011 (Art. 16) e o Decreto Estadual SP 8.468/1976 (Art. 18). Quando os limites diferem, vale o menor valor numérico permitido. No Cianeto Total, por exemplo, o CONAMA 430 permite 1,00 mg/L e o Decreto SP 8.468 permite 0,20 mg/L, então o sistema adota 0,20 mg/L como teto.

### C. Impacto no Rio Piracicaba (P3 vs P4)
- Compara a concentração a jusante (P4) com os limites máximos e mínimos da CONAMA 357/2005 para corpos hídricos Classe 2 (incluindo mínimo de OD e faixa de pH) e variação térmica de 3 °C.
- Calcula o delta absoluto (`P4 - P3`) e o percentual de variação.
- Dispara alerta de impacto se P4 ultrapassar os limites da Classe 2, ou aviso de atenção quando houver elevação igual ou superior a 20% atribuível ao lançamento da ETE.

## 6. Rotas e fluxo da aplicação

1. `GET /` (Relatório de Excel): tela de seleção de planilha `.xlsx` e histórico de campanhas carregadas na sessão.
2. `POST /importar`: lê a planilha via pandas, roda os cálculos, salva na sessão em memória e renderiza o relatório.
3. `GET /importar-pdf` (Leitor de PDF): tela de seleção de arquivo PDF e histórico de laudos da sessão.
4. `POST /importar-pdf`: extrai metadados e amostras P1 a P4 (de laudos laboratoriais ou de PDFs exportados pelo sistema), calcula eficiências, atualiza a sessão de forma idempotente e exibe o parecer ambiental.
5. `GET /dashboard` (Dashboard Ambiental): painel com KPIs, filtros de campanha e parâmetro, 5 gráficos em Chart.js, listas de alertas e histórico consolidado (`Cache-Control: no-store`).
6. `GET /api/dashboard`: endpoint JSON (`Cache-Control: no-store`) que alimenta os filtros, gráficos e listas no Dashboard.
7. `GET /relatorio/<codigo_laudo>`: exibe os detalhes de uma campanha da sessão (KPIs, eficiência, monitoramento do rio e medições em P2).
8. `GET /relatorio/<codigo_laudo>/pdf`: gera em memória e entrega o download do laudo técnico em PDF.
9. `POST /laudo/<codigo_laudo>/excluir` e `POST /laudos/limpar`: remove uma campanha ou limpa toda a sessão em memória, invalidando caches de IA vinculados e mantendo intactas as tabelas de referência no SQLite.
10. Alertas por e-mail (`POST /relatorio/<codigo_laudo>/enviar-alerta`, `POST /alertas/enviar`, `GET /relatorio/<codigo_laudo>/alerta-preview`, `POST /api/alertas/enviar`): pré-visualização e disparo manual ou automático via SMTP, Resend, Brevo ou Modo Simulação, com anexo opcional do PDF e proteção contra Header Injection, CSRF e excesso de disparos (rate limit).
11. Parecer preliminar automático (`GET /relatorio/<codigo_laudo>/parecer-txt`, `POST /relatorio/<codigo_laudo>/parecer-ia`, `GET /api/relatorio/<codigo_laudo>/parecer`): diagnóstico por campanha ou consolidado multi-campanha, exportação em `.txt`, API JSON e narrativa complementar via IA.
12. Assistente IA (`GET /assistente-ia`, `GET /api/ia/status`, `POST /api/ia/perguntar`, `POST /api/ia/diagnostico`, `POST /api/ia/limpar`): chat isolado por sessão sobre os laudos importados e diagnóstico executivo consolidado (Gemini com fallback/cooldown, Groq e OpenAI).
13. Tendências históricas e previsões (`GET /tendencias`, `GET /api/tendencias`): regressão linear (OLS), projeções (+1, +3 ou +6 meses) com faixa de predição (~80%), gráficos em Chart.js e Radar de Risco Preditivo.

## 7. Estágios de evolução do software

- [x] Nível básico (concluído):
  - Importação e validação de planilhas Excel.
  - Banco relacional com 22 parâmetros regulamentados e seed automatizado.
  - Cálculo de eficiência de tratamento da ETE.
  - Comparação com a norma mais restritiva.
  - Relatório técnico na web e exportação em PDF.

- [x] Nível intermediário (concluído):
  - Leitura de PDFs laboratoriais e relatórios exportados pelo sistema via `pypdf`, sem depender de número fixo de páginas e com detecção de PDFs escaneados.
  - Divisão da interface em seções dedicadas (Relatório de Excel, Leitor de PDF e Dashboard Ambiental).
  - Dashboard Ambiental com filtros, gráficos Chart.js (conformidade, eficiência histórica, Rio Piracicaba, série de parâmetro em P2 e ranking de não conformidades).
  - Sessão em memória para campanhas importadas, exclusão e limpeza sincronizadas, limite de upload de 16 MB e ícone SVG próprio com favicon.

- [x] Nível avançado (concluído):
  - Parecer preliminar automático com plano de ação por parâmetro, exportação `.txt`, API JSON e narrativa complementar via IA.
  - Assistente IA multi-provedor (Google Gemini com fallback/cooldown, Groq AI e OpenAI) com chat técnico e diagnóstico executivo isolados por sessão.
  - Alertas manuais e automáticos via e-mail (SMTP, Resend API, Brevo API e Modo Simulação) com pré-visualização HTML e anexo do laudo em PDF.
  - Aba de Tendências Históricas e Previsões com regressão linear OLS, intervalo de predição (~80%) e Radar de Risco Preditivo para ETE e Rio Piracicaba.

## 8. Diretrizes de código e comunicação

1. Textos e documentação seguem as regras de `skills/SKILL.md` (Humanizer): português direto e natural, sem travessões longos (`—`), sem negrito decorativo em listas, sem fórmulas de IA ou repetições de fechamento.
2. Qualquer alteração de interface ou nova tela segue a identidade visual, os componentes e as regras técnicas de `skills/front-skill.md`.
3. Toda escrita no banco de dados usa bloco `try/except` com `db.session.rollback()` no tratamento de exceções.
4. A reimportação de uma campanha com o mesmo código substitui os dados anteriores na sessão de forma idempotente.
5. Comentários e docstrings em português entram apenas em partes importantes, classes ou regras não óbvias. Funções curtas e nomes de variáveis devem se explicar sozinhos, com responsabilidades separadas.

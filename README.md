# Sistema de Avaliação Ambiental - ETE Evonik

Aplicação web desenvolvida para o Hackathon Evonik + ETEC com foco na automação da análise de laudos laboratoriais de efluentes industriais e na avaliação de impacto ambiental no corpo receptor (Rio Piracicaba, Classe 2).

## Por que a aplicação foi feita

O acompanhamento mensal de uma Estação de Tratamento de Efluentes (ETE) exige cruzar dezenas de parâmetros físico-químicos contra legislações federais e estaduais que possuem limites diferentes para a mesma substância. Quando essa conferência é feita manualmente em planilhas ou PDFs, o processo fica lento e sujeito a erros de interpretação normativa.

Este sistema substitui a conferência manual por um fluxo automatizado, padronizado e auditável: basta enviar a planilha Excel ou o laudo laboratorial em PDF para que o sistema extraia os resultados, aplique automaticamente a norma mais restritiva, calcule a eficiência de remoção da ETE, avalie o impacto no rio e gere relatórios técnicos prontos para exportação em PDF.

## Pontos de monitoramento (P1 a P4)

O monitoramento ambiental acompanha quatro pontos fixos de coleta ao longo do ciclo de tratamento e lançamento:

| Ponto | Nome | Matriz | Finalidade |
| --- | --- | --- | --- |
| **P1** | Efluente Bruto (Entrada da ETE) | Efluente Líquido | Referência de carga poluidora antes do tratamento para o cálculo de eficiência da estação. |
| **P2** | Efluente Tratado (Saída da ETE) | Efluente Líquido | Ponto de lançamento após tratamento. Validado diretamente contra os limites legais de emissão e comparado com P1 para medir a remoção. |
| **P3** | Rio à Montante | Água Superficial | Condição natural do Rio Piracicaba antes do ponto de descarte da ETE. |
| **P4** | Rio à Jusante | Água Superficial | Qualidade da água após a mistura do efluente tratado. Comparado com P3 e com os padrões da Classe 2 para investigar possíveis impactos. |

## Regras ambientais e legislações aplicadas

O banco de referência local (`instance/monitoramento.db`) mantém cadastrados os 4 pontos de coleta, 3 normas ambientais e 22 parâmetros regulamentados com suporte a sinônimos e símbolos químicos:

- **Norma mais restritiva em P2:** cada medição no efluente tratado é confrontada simultaneamente com a **Resolução CONAMA 430/2011 (Art. 16)** e o **Decreto Estadual SP 8.468/1976 (Art. 18)**. Quando as duas normas divergem, prevalece automaticamente o limite mais rigoroso (por exemplo, Cianeto Total adota `0,20 mg/L` do Decreto SP em vez de `1,00 mg/L` do CONAMA 430).
- **Eficiência de remoção da ETE (P1 vs P2):** calculada pela fórmula `((P1 - P2) / P1) * 100` para parâmetros de carga (`DBO5,20`, `DQO` e `SST`), com verificação legal da meta de remoção mínima de `DBO5,20` (`>= 60%` pela CONAMA 430/2011) e concentração máxima (`<= 60,0 mg/L` pelo Decreto SP 8.468/1976).
- **Impacto no Rio Piracicaba (P3 vs P4):** confronta P4 com os limites máximos e mínimos da **Resolução CONAMA 357/2005 (Água Doce Classe 2)**, monitora variação térmica `>= 3,0 °C` na zona de mistura e dispara avisos de atenção quando há elevação igual ou superior a `20%` entre montante e jusante.

## Principais funcionalidades

- **Importação de planilhas Excel (`.xlsx`):** leitura via `pandas` e `openpyxl`, reconhecimento flexível de colunas e sinônimos, suporte a números no formato brasileiro (`1.200,50`) e limites de quantificação (`< LQ`), datas no padrão `DD/MM/YYYY` e planilhas com múltiplas campanhas mensais.
- **Leitor automático de laudos PDF:** extração de texto via `pypdf` compatível tanto com laudos laboratoriais (independente do número fixo de páginas) quanto com relatórios técnicos gerados pelo próprio sistema, com aviso claro para PDFs escaneados sem texto selecionável.
- **Dashboard Ambiental interativo:** painel consolidado com 4 cartões de KPIs, filtros dinâmicos por campanha e por parâmetro via API JSON (`/api/dashboard`), 5 gráficos em `Chart.js` (conformidade em P2, eficiência histórica da ETE, comparativo P3 vs P4 no Rio Piracicaba, série histórica do parâmetro selecionado e ranking de não conformidades), painéis de alertas e tabela consolidada com busca rápida.
- **Parecer técnico e exportação em PDF:** visualização web detalhada por campanha (`/relatorio/<codigo_laudo>`) e geração de laudo técnico oficial em PDF diretamente em memória via `xhtml2pdf`, sem gravar arquivos temporários no disco.
- **Parecer preliminar automático:** diagnóstico técnico gerado automaticamente em cada relatório (individual ou consolidado multi-campanha) com classificação global, síntese executiva, análise de P2, eficiência da ETE, avaliação do Rio Piracicaba, recomendações priorizadas por parâmetro violado, exportação em `.txt` (`/relatorio/<codigo_laudo>/parecer-txt`) e endpoint JSON (`/api/relatorio/<codigo_laudo>/parecer`).
- **Alertas por e-mail (híbrido):** disparo manual pela tela do relatório com pré-visualização HTML (`/relatorio/<codigo_laudo>/alerta-preview`), anexo opcional do laudo oficial em PDF, API JSON (`/api/alertas/enviar`) e disparo automático pós-importação em segundo plano (`ALERTA_EMAIL_AUTO=true`). Suporta **SMTP** (STARTTLS/SSL), **Resend API** e **Brevo API** (HTTPS) com fallback automático para **Modo Simulação** quando não há credenciais no `.env`.
- **Assistente de Inteligência Artificial (`/assistente-ia`):** integração multi-provedor via HTTPS nativo (**Google Gemini** com fallback automático e cooldown em picos `503`/`429`, **Groq AI** e **OpenAI**), com chat técnico conectado aos laudos da sessão (`/api/ia/perguntar`), diagnóstico executivo consolidado (`/api/ia/diagnostico`) e aprimoramento narrativo do parecer preliminar (`/relatorio/<codigo_laudo>/parecer-ia`).
- **Tendências históricas e previsões (`/tendencias`):** regressão linear (OLS) sobre as campanhas importadas com coeficiente R², projeções futuras (+1, +3 ou +6 meses) com faixa de predição (~80%), 3 gráficos interativos em `Chart.js` via `/api/tendencias` (Efluente P2, Eficiência da ETE e Rio Piracicaba P4) e Radar de Risco Preditivo para antecipar potenciais desvios legais.
- **Sessão em memória isolada:** as campanhas importadas ficam armazenadas apenas na memória e isoladas por sessão de navegador (com proteção concorrente, limite de memória e expiração automática após 6 horas de inatividade), enquanto o SQLite mantém apenas as tabelas de referência legal e é inicializado automaticamente na primeira execução.
- **Segurança e robustez:** proteção CSRF em todos os formulários e endpoints `POST`, rate limit por sessão nas rotas de IA e e-mail, proteção contra SMTP Header Injection e delimitação contra prompt injection nos dados enviados à IA, validação real do tipo de arquivo por assinatura (Magic Bytes) com proteção contra zip-bomb real, path traversal e XXE em planilhas `.xlsx`, limites anti-DoS em parsers de Excel/PDF, bloqueio anti-SSRF/LFI na geração de PDF (`xhtml2pdf`), limite de upload de 16 MB com tratamento HTTP 413, cabeçalhos HTTP de segurança (`Content-Security-Policy` com `script-src` sem `'unsafe-inline'`, `Cache-Control: no-store`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy` e `HSTS` quando HTTPS estiver ativo), cookies de sessão `HttpOnly`/`SameSite=Lax`, página personalizada de erro (`erro.html`) com exibição dinâmica para qualquer código HTTP (`HTTPException` e 500) e interface responsiva para desktop, tablet e celular.

## Tecnologias utilizadas

- **Back-end:** Python 3.14, Flask, Flask-SQLAlchemy, SQLAlchemy e python-dotenv
- **Banco de referência:** SQLite (`instance/monitoramento.db`)
- **Processamento de dados e documentos:** pandas, openpyxl, pypdf e xhtml2pdf
- **Front-end:** HTML5, Jinja2, Tailwind CSS v4 (compilado via Tailwind CLI), CSS customizado, JavaScript puro (Vanilla JS), Chart.js e ícones vetoriais no padrão Lucide SVG

## Estrutura do projeto

```text
HACKATON/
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
│   │   │   ├── input.css             # Entrada do Tailwind CSS CLI (tema Evonik e diretórios monitorados)
│   │   │   ├── style.css             # Design system, grade blueprint, spinner, scroll e regras responsivas
│   │   │   └── tailwind.css          # Folha compilada e minificada pelo Tailwind CLI
│   │   ├── images/
│   │   │   ├── icon.svg              # Ícone principal da aplicação e favicon
│   │   │   └── tubo-de-ensaio.png    # Ilustração exibida na página personalizada de erro
│   │   └── js/
│   │       ├── app.js                # Dropzones, filtros de tabela, alertas fecháveis e loader
│   │       ├── assistente_ia.js      # Chat interativo e diagnóstico executivo do Assistente IA
│   │       ├── dashboard.js          # Lógica interativa, filtros via API JSON e gráficos Chart.js do Dashboard
│   │       ├── loader-init.js        # Restaura e limpa o overlay de carregamento sem scripts inline
│   │       └── tendencias.js         # Filtros dinâmicos e gráficos Chart.js de tendências e previsões
│   └── templates/
│       ├── _alerta_email_panel.html  # Partial do painel de disparo e pré-visualização de alertas por e-mail
│       ├── _head_assets.html         # Partial compartilhado de favicon, fontes e Tailwind CSS compilado
│       ├── _historico_laudos.html    # Partial compartilhado da tabela de campanhas carregadas na sessão
│       ├── _parecer_preliminar.html  # Partial do card de parecer preliminar automático e plano de ação
│       ├── _relatorio_macros.html    # Macros Jinja2 de badges e tabelas do parecer técnico
│       ├── assistente_ia.html        # Aba Assistente IA Ambiental (chat técnico e diagnóstico executivo)
│       ├── base.html                 # Layout base com navegação responsiva e rodapé
│       ├── index.html                # Aba Relatório de Excel
│       ├── importar_pdf.html         # Aba Leitor de PDF
│       ├── dashboard.html            # Aba Dashboard Ambiental
│       ├── email_alerta.html         # Template HTML responsivo dos e-mails de alerta ambiental
│       ├── relatorio.html            # Parecer técnico detalhado
│       ├── relatorio_pdf.html        # Template A4 para exportação em PDF
│       ├── tendencias.html           # Aba Tendências Históricas, Previsões e Radar de Risco Preditivo
│       └── erro.html                 # Página personalizada para códigos de erro HTTP (400, 404, 500, etc.)
├── context/
│   └── DEV-INSTRUCTIONS.md           # Documentação técnica e diretrizes do projeto
├── instance/
│   └── monitoramento.db              # Banco SQLite gerado localmente pelo init_db.py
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
- Python 3.10 ou superior instalado
- Node.js 20 ou superior (necessário apenas para recompilar o Tailwind CSS ao alterar templates ou estilos; o arquivo compilado `app/static/css/tailwind.css` já acompanha o repositório)

### Inicialização rápida no Windows

Para subir a aplicação automaticamente (criação de `.venv`, instalação de dependências, inicialização do banco e abertura do navegador), basta executar o arquivo `iniciar.bat` na raiz do projeto.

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

5. Acesse no navegador: `http://127.0.0.1:5000`

### Compilação do Tailwind CSS (desenvolvimento front-end)

O arquivo `app/static/css/tailwind.css` já fica versionado pronto para uso. Se você adicionar ou alterar classes utilitárias nos templates HTML ou arquivos JS, instale as dependências Node e execute o Tailwind CLI:

```powershell
npm install
npm run css:build
```

Para recompilar automaticamente enquanto edita o front-end:

```powershell
npm run css:watch
```

### Variáveis de ambiente opcionais (`.env`)

Você pode criar um arquivo `.env` na raiz do projeto (ignorado pelo Git, usando `.env.example` como referência) para personalizar o ambiente, ativar o envio real de alertas por e-mail e habilitar o Assistente de Inteligência Artificial:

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

Este projeto está licenciado sob a licença MIT. Consulte o arquivo [LICENSE](LICENSE) para mais detalhes.

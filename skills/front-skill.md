---
name: fluens-frontend
description: |
  Mantém a identidade visual, os tokens de design, os componentes e os padrões
  técnicos do front-end do Fluens. Use ao criar ou editar templates HTML, CSS,
  scripts de interface, telas novas (como login e painel administrativo) ou
  gráficos em Chart.js no projeto.
license: MIT
metadata:
  version: "1.0.0"
---

# Fluens Frontend: identidade visual e padrões de interface

Este guia define como manter a consistência visual e técnica em todas as telas do Fluens. Siga estes tokens, componentes e regras sempre que criar uma nova página (como login ou painel de administração) ou alterar qualquer interface existente.

## Direção visual

O Fluens usa uma estética industrial-técnica limpa, inspirada em estações de telemetria ambiental:

- Fundo claro `#fafbfc` com grade técnica sutil (`.blueprint-grid`, células de `28px` em `rgba(2, 132, 199, 0.035)`).
- Superfícies brancas (`#ffffff`) com bordas nítidas de `1px` (`#e2e8f0`) e sombras discretas.
- Acento de marca único em azul (`#0284C7`) reservado para ações primárias, estado ativo na navegação, eyebrows e destaques principais.
- Densidade organizada e leitura rápida: dados numéricos e técnicos em fonte monoespaçada, texto corrido em fonte sans-serif limpa.

Evite:
- Gradientes coloridos chamativos, neon, glassmorphism pesado em cartões de conteúdo ou sombras profundas.
- Paletas paralelas fora dos tokens abaixo.
- Emojis na interface (use apenas ícones Lucide SVG).
- Títulos e badges em excesso que disputem atenção com os dados.

## Marca e nome

- Nome do sistema: `Fluens`
- Subtítulo padrão: `Sistema de Avaliação Ambiental`
- Logotipo e favicon: `app/static/images/fluens-logo.png` (emblema geométrico azul com fundo transparente em proporção 1:1; usar `object-contain shrink-0` sem sombra quadrada)
- Título `<title>` das páginas: `<Nome da Página> - Fluens`

## Tokens de cor

Tokens declarados em `app/static/css/input.css` (`@theme`) e `app/static/css/style.css` (`:root`):

### Marca Fluens
- Primária: `#0284C7` (`--fluens-primary` / `--color-fluens`)
- Hover primário: `#0369A1` (`--fluens-hover` / `--color-fluens-hover`)
- Escura / borda de botão primário: `#075985` (`--fluens-dark` / `--color-fluens-dark`)
- Fundo suave selecionado: `#f0f9ff` (`--fluens-tint` / `--color-fluens-tint`)
- Borda de destaque suave: `#bae6fd` (`--fluens-border` / `--color-fluens-border`)

### Superfícies, bordas e texto
- Fundo da página: `#fafbfc` (`--surface-bg`)
- Cartão: `#ffffff` (`--surface-card`)
- Cabeçalho de cartão / tabela: `#f8fafc`
- Borda padrão: `#e2e8f0` (`--border-light`)
- Borda forte / hover: `#cbd5e1` (`--border-strong`)
- Texto principal: `#0f172a` (`--text-main` / `text-slate-900`)
- Texto secundário: `#475569` e `#64748b` (`--text-muted` / `text-slate-600`)
- Texto sutil / metadados: `#94a3b8` (`--text-subtle` / `text-slate-400`)

### Semântica de status (badges, alertas e KPIs)
- Conforme / sucesso / ativo: fundo `#ecfdf5`, texto `#047857`, borda `#a7f3d0` (`.stamp-conforme`, escala Tailwind `emerald`).
- Violação / erro / crítico / bloqueado: fundo `#fef2f2`, texto `#b91c1c`, borda `#fecaca` (`.stamp-violacao`, escala Tailwind `rose`).
- Atenção / aviso / pendente: fundo `#fffbeb`, texto `#b45309`, borda `#fde68a` (`.stamp-atencao`, escala Tailwind `amber`).
- Informativo / neutro: fundo `#f8fafc`, texto `#475569`, borda `#e2e8f0` (`.stamp-info`, escala Tailwind `slate`).

### Paleta de gráficos (Chart.js)
- Série principal (P2 / DBO / Jusante P4): `#0284C7`
- Projeção / previsão tracejada: `#0891b2` (P2) ou `#d97706` (Rio P4)
- Faixa de predição (~80%): preenchimento `rgba(2, 132, 199, 0.09)` e borda `rgba(2, 132, 199, 0.18)`
- Referência comparativa (Montante P3 / DQO): `#64748b` (P3) e `#475569` (DQO)
- Remoção SST / conformidade: `#059669`
- Linha de teto legal máximo / meta crítica: `#dc2626` (tracejada `[4, 4]`)
- Linha de limite mínimo: `#d97706` (tracejada `[4, 4]`)
- Grade de eixos: `rgba(148, 163, 184, 0.16)`

## Tipografia

Fontes carregadas em `app/templates/_head_assets.html`:

- `Inter` (`font-sans`): títulos, botões, navegação, rótulos de formulário e parágrafos.
- `JetBrains Mono` (`font-mono`): eyebrows de seção, códigos, tags técnicas, cabeçalhos de tabela (`lab-table th`), badges (`stamp-badge`), datas e métricas numéricas.

Hierarquia padrão de cabeçalho de página:
```html
<div class="max-w-2xl">
    <div class="inline-flex items-center space-x-2 text-xs font-mono text-[#0284C7] mb-2 font-semibold">
        <span>CATEGORIA DO MÓDULO</span>
        <span class="text-slate-300">/</span>
        <span class="text-slate-500 font-normal">SUBCATEGORIA</span>
    </div>
    <h1 class="text-2xl sm:text-3xl font-bold text-slate-900 tracking-tight">
        Título da Página
    </h1>
    <p class="text-sm text-slate-600 mt-1.5 leading-relaxed">
        Descrição objetiva em uma ou duas linhas.
    </p>
</div>
```

Sempre aplique `font-variant-numeric: tabular-nums` (ou `tabular-nums`) em números que mudam dinamicamente ou ficam alinhados em tabelas e KPIs.

## Estrutura de layout e navegação

### Páginas internas (herdam `base.html`)
- Menu lateral fixo à esquerda no desktop (`260px` expandido, `74px` recolhido via `html.sidebar-collapsed`), com seção de marca no topo, grupos de navegação com `.sidebar-section-label` e rodapé `.sidebar-footer`.
- Abaixo de `1024px` (`lg`), o menu vira um drawer deslizante controlado por `#sidebar-mobile-open`, `#sidebar-mobile-close` e `#sidebar-backdrop`, acompanhado pela `.mobile-topbar`.
- A área principal (`.app-main-wrapper`) usa `max-w-6xl mx-auto px-4 sm:px-6 lg:px-8` para flash alerts, `<main>` e `<footer>`.
- Ao adicionar novos itens na sidebar (por exemplo, Painel Administrativo ou perfil do usuário):
  - Agrupe em `.sidebar-section` com `.sidebar-section-label` curto em caixa alta via CSS.
  - Use `.sidebar-nav-item` com ícone Lucide SVG `16x16` (`class="sidebar-nav-icon shrink-0"`), `<span class="sidebar-nav-label">`, atributo `title` (usado como tooltip no modo recolhido) e `aria-current="page"` + classe `.active` na rota ativa.
  - Mantenha a compatibilidade com o modo recolhido (`html.sidebar-collapsed`), onde textos `.sidebar-nav-label` e `.sidebar-brand-text` ficam ocultos e apenas os ícones permanecem centralizados.

### Páginas isoladas (sem sidebar)
Telas de autenticação (login, cadastro, esqueci minha senha e redefinição) estendem `_auth_base.html` em layout dividido (split-screen):
- Coluna esquerda (`bg-white`, `lg:w-[46%] xl:w-[44%]`): marca compacta no topo (`fluens-logo.png`), formulário centralizado (`max-w-[380px]`) com campos `.auth-field` / `.auth-input-wrap`, ícones Lucide SVG, alternador de senha em `auth.js` e botão `.btn-industrial-primary` em largura total.
- Painel direito (`hidden lg:flex lg:flex-1`, `.auth-brand-pane`): fundo azul Fluens (`#0284C7`) com grade blueprint branca sutil, linha divisória reta sem bordas nem cantos arredondados e bloco tipográfico branco em destaque (`text-3xl xl:text-4xl`).
- A exceção intencional de tema escuro (`#1a1a1a`) é exclusiva da página `erro.html`.

## Componentes existentes

Reutilize as classes já definidas em `app/static/css/style.css` antes de criar estilos novos:

- Cartões: `.station-card`, `.station-card-header` (fundo `#f8fafc` com borda inferior) e `.station-card-body` (padding `20px`, `14px` no mobile).
- Cartões de KPI: `.telemetry-card`, `.telemetry-label`, `.telemetry-value` e `.telemetry-subtext`.
- Botões:
  - `.btn-industrial-primary`: ação principal da tela ou formulário (fundo `#0284C7`, borda `#075985`, texto branco).
  - `.btn-industrial-secondary`: ações auxiliares, voltar, cancelar, filtros ou links secundários.
  - `.btn-industrial-danger`: exclusão, revogação, limpeza ou encerramento destrutivo.
- Tabelas: `<div class="overflow-x-auto"><table class="lab-table">` com cabeçalhos monoespaçados em caixa alta e hover suave `rgba(2, 132, 199, 0.02)`.
- Campos de formulário e busca: `.table-search-input` para selects e buscas compactas e `.auth-field` / `.auth-input-wrap` para formulários de autenticação. O foco de todos os campos deve ser discreto em grafite (`border-color: #475569` e `box-shadow: 0 0 0 2px rgba(15, 23, 42, 0.06)`), sem brilho azul forte.
- Selos e metadados: `.stamp-badge` combinado com `.stamp-conforme`, `.stamp-violacao`, `.stamp-atencao` ou `.stamp-info`; `.file-spec-tag` para tags técnicas curtas.
- Dropzone de upload: `.industrial-dropzone` e `.file-selected-card`.
- Mensagens flash: use o padrão `data-flash-alert` com prefixo `[ERRO]` ou `[SUCESSO]` e botão `data-flash-dismiss`.

## Iconografia

Todos os ícones da interface seguem o padrão Lucide SVG inline:

```html
<svg class="shrink-0" xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
    ...
</svg>
```

- Tamanhos padrão: `14px` em botões compactos e badges, `16px` na sidebar e botões padrão, `18px` a `22px` em destaques ou estados vazios.
- Use sempre `stroke="currentColor"` para herdar a cor do estado normal, hover e ativo.

## Regras técnicas de front-end

### Segurança e CSP
A aplicação envia `Content-Security-Policy` restritiva (`script-src 'self' https://cdn.jsdelivr.net`):
- Nunca adicione `<script>` inline nos templates HTML.
- Nunca use atributos de evento inline (`onclick`, `onsubmit`, `onchange`).
- Coloque todo código JavaScript em `app/static/js/*.js` e conecte eventos via `addEventListener` e atributos `data-*`.
- Para ações destrutivas em formulários `POST`, use `data-confirm="Mensagem..."` (tratado automaticamente em `app.js`) e inclua sempre `<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">`.
- Ao renderizar texto dinâmico vindo de APIs ou entrada do usuário no DOM, use `textContent` ou escape HTML explícito para evitar XSS.

### Compilação do Tailwind CSS e cache
- O projeto usa Tailwind CSS v4 via CLI (`app/static/css/input.css` -> `app/static/css/tailwind.css`).
- Sempre que adicionar novas classes utilitárias em `app/templates/` ou `app/static/js/`, execute `npm run css:build`.
- Ao alterar `style.css`, `tailwind.css` ou arquivos em `app/static/js/`, incremente o parâmetro `?v=` correspondente no template (`_head_assets.html` ou `base.html`) para evitar cache antigo no navegador.

### Responsividade e acessibilidade
- Use `min-w-0` em colunas flex/grid para evitar estouro horizontal com tabelas e gráficos.
- Envolva tabelas em `div.overflow-x-auto`.
- Todo botão composto apenas por ícone deve ter `aria-label` e `title`.
- Botões de envio com estado de carregamento devem respeitar `disabled` (`opacity-55 cursor-not-allowed`) e restaurar o estado em `pageshow`.

## Checklist antes de finalizar alterações de interface

1. Reutilizou os componentes de `style.css` (`station-card`, `btn-industrial-*`, `stamp-badge`, `lab-table`, `telemetry-card`) em vez de inventar estilos paralelos?
2. Respeitou a paleta (`#0284C7`, neutros `slate`, semântica `emerald` / `rose` / `amber`) e o par tipográfico `Inter` + `JetBrains Mono`?
3. Garantiu zero scripts inline, zero handlers inline e presença de `csrf_token` nos formulários `POST`?
4. Manteve apenas ícones Lucide SVG (sem emojis) e o nome `Fluens` sem referências antigas?
5. Executou `npm run css:build` e testou a tela no desktop (sidebar expandida e recolhida) e no mobile?

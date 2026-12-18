import atexit
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr
import json
import logging
import os
import re
import smtplib
import ssl
import urllib.error
import urllib.request
from flask import flash, has_request_context, render_template
from app.services import gerar_pdf_relatorio, obter_contexto_relatorio
from app.utils import ler_bool_env, ler_campo, ler_int_env, obter_logger, sanitizar_slug_arquivo


_LOGGER = logging.getLogger(__name__)

_REGEX_EMAIL = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$"
)
_REGEX_CONTROLE_CABECALHO = re.compile(r'[\r\n\x00-\x1f\x7f]+')
_REGEX_ESPACOS_MULTI = re.compile(r'\s+')
_REGEX_SEP_DESTINATARIOS = re.compile(r'[,;]+')
_MAX_DESTINATARIOS = 20
_MAX_ALERTAS_AUTO_POR_IMPORTACAO = 10
_TIMEOUT_PADRAO_SEGUNDOS = 15
_PROVEDORES_SUPORTADOS = ('auto', 'smtp', 'resend', 'brevo', 'simulacao')
_ROTULOS_PROVEDOR = {
    'smtp': 'SMTP',
    'resend': 'Resend API (HTTPS)',
    'brevo': 'Brevo API (HTTPS)',
    'simulacao': 'Modo Simulação',
}
_SSL_CONTEXT = ssl.create_default_context()
_CACHE_STATUS_EMAIL: tuple | None = None

# Pool limitado evita abertura descontrolada de threads em múltiplas importações simultâneas
_EMAIL_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix='fluens-alerta-email')
atexit.register(_EMAIL_EXECUTOR.shutdown, wait=False)


def _limpar_cabecalho(texto: str, max_len: int = 240) -> str:
    """Remove caracteres de controle e quebras de linha para evitar SMTP Header Injection."""
    limpo = _REGEX_CONTROLE_CABECALHO.sub(' ', str(texto or ''))
    limpo = _REGEX_ESPACOS_MULTI.sub(' ', limpo).strip()
    return limpo[:max_len]


def validar_e_normalizar_destinatarios(destinatarios) -> tuple[list[str], list[str]]:
    """
    Valida uma lista ou string (separada por vírgula ou ponto e vírgula) de e-mails.
    Rejeita caracteres de controle/quebras de linha (proteção contra Header Injection)
    e retorna (validos_sem_duplicados, invalidos).
    """
    if destinatarios is None:
        return [], []

    if isinstance(destinatarios, str):
        itens_brutos = _REGEX_SEP_DESTINATARIOS.split(destinatarios)
    elif isinstance(destinatarios, (list, tuple, set)):
        itens_brutos = []
        for entrada in destinatarios:
            if entrada is None:
                continue
            itens_brutos.extend(_REGEX_SEP_DESTINATARIOS.split(str(entrada)))
    else:
        itens_brutos = _REGEX_SEP_DESTINATARIOS.split(str(destinatarios))

    validos = []
    vistos = set()
    invalidos = []

    for bruto in itens_brutos:
        if not bruto or not bruto.strip():
            continue
        if any(ch in bruto for ch in ('\r', '\n', '\x00')):
            invalidos.append(_limpar_cabecalho(bruto, 120))
            continue
        candidato = bruto.strip()
        if len(candidato) > 254 or not _REGEX_EMAIL.match(candidato):
            invalidos.append(candidato[:120])
            continue
        chave = candidato.lower()
        if chave not in vistos:
            vistos.add(chave)
            validos.append(candidato)

    if len(validos) > _MAX_DESTINATARIOS:
        raise ValueError(
            f"O limite máximo por disparo é de {_MAX_DESTINATARIOS} destinatários."
        )

    return validos, invalidos


def carregar_configuracao_email() -> dict:
    """
    Lê a configuração de envio de alertas a partir das variáveis de ambiente (.env).
    Em modo 'auto', seleciona Resend, Brevo, SMTP ou cai em 'simulacao' sem interromper o app.
    """
    provedor_config = (os.environ.get('EMAIL_PROVIDER') or 'auto').strip().lower()
    if provedor_config not in _PROVEDORES_SUPORTADOS:
        provedor_config = 'simulacao'

    resend_api_key = (os.environ.get('RESEND_API_KEY') or '').strip()
    brevo_api_key = (os.environ.get('BREVO_API_KEY') or '').strip()
    smtp_host = (os.environ.get('SMTP_HOST') or '').strip()
    smtp_port = ler_int_env('SMTP_PORT', 587, minimo=1, maximo=65535)
    smtp_user = (os.environ.get('SMTP_USER') or '').strip()
    smtp_password = os.environ.get('SMTP_PASSWORD') or ''
    smtp_use_ssl = ler_bool_env('SMTP_USE_SSL', smtp_port == 465)
    smtp_use_tls = ler_bool_env('SMTP_USE_TLS', not smtp_use_ssl)
    timeout = ler_int_env('SMTP_TIMEOUT', _TIMEOUT_PADRAO_SEGUNDOS, minimo=3, maximo=60)

    if provedor_config == 'auto':
        if resend_api_key:
            provedor_ativo = 'resend'
        elif brevo_api_key:
            provedor_ativo = 'brevo'
        elif smtp_host:
            provedor_ativo = 'smtp'
        else:
            provedor_ativo = 'simulacao'
    else:
        provedor_ativo = provedor_config

    remetente_email = (
        os.environ.get('ALERTA_EMAIL_REMETENTE')
        or os.environ.get('SMTP_FROM')
        or smtp_user
        or 'alertas@fluens.local'
    ).strip()
    remetente_nome = _limpar_cabecalho(
        os.environ.get('ALERTA_EMAIL_NOME_REMETENTE') or 'Fluens - Monitoramento Ambiental',
        max_len=120,
    )
    destinatarios_padrao_raw = (os.environ.get('ALERTA_EMAIL_DESTINATARIOS') or '').strip()

    return {
        'provedor_config': provedor_config,
        'provedor_ativo': provedor_ativo,
        'smtp_host': smtp_host,
        'smtp_port': smtp_port,
        'smtp_user': smtp_user,
        'smtp_password': smtp_password,
        'smtp_use_tls': smtp_use_tls,
        'smtp_use_ssl': smtp_use_ssl,
        'resend_api_key': resend_api_key,
        'brevo_api_key': brevo_api_key,
        'remetente_email': _limpar_cabecalho(remetente_email, max_len=254),
        'remetente_nome': remetente_nome,
        'destinatarios_padrao_raw': destinatarios_padrao_raw,
        'auto_disparo': ler_bool_env('ALERTA_EMAIL_AUTO', False),
        'auto_anexar_pdf': ler_bool_env('ALERTA_EMAIL_AUTO_ANEXAR_PDF', True),
        'incluir_atencao_rio': ler_bool_env('ALERTA_EMAIL_INCLUIR_ATENCAO_RIO', True),
        'timeout': timeout,
    }


def obter_status_configuracao_email() -> dict:
    """Retorna metadados seguros (sem credenciais) com cache reativo às variáveis de ambiente."""
    global _CACHE_STATUS_EMAIL
    chave_env = (
        os.environ.get('EMAIL_PROVIDER'),
        bool(os.environ.get('RESEND_API_KEY')),
        bool(os.environ.get('BREVO_API_KEY')),
        bool(os.environ.get('SMTP_HOST')),
        os.environ.get('ALERTA_EMAIL_DESTINATARIOS'),
        os.environ.get('ALERTA_EMAIL_AUTO'),
        os.environ.get('ALERTA_EMAIL_AUTO_ANEXAR_PDF'),
    )
    if _CACHE_STATUS_EMAIL is not None and _CACHE_STATUS_EMAIL[0] == chave_env:
        return _CACHE_STATUS_EMAIL[1]

    cfg = carregar_configuracao_email()
    try:
        destinatarios_validos, _ = validar_e_normalizar_destinatarios(cfg['destinatarios_padrao_raw'])
    except ValueError:
        destinatarios_validos = []

    provedor = cfg['provedor_ativo']
    status = {
        'provedor': provedor,
        'provedor_rotulo': _ROTULOS_PROVEDOR.get(provedor, 'Modo Simulação'),
        'modo_real': provedor != 'simulacao',
        'destinatarios_padrao': ', '.join(destinatarios_validos),
        'total_destinatarios_padrao': len(destinatarios_validos),
        'auto_disparo': cfg['auto_disparo'],
        'auto_anexar_pdf': cfg['auto_anexar_pdf'],
    }
    _CACHE_STATUS_EMAIL = (chave_env, status)
    return status


def montar_resumo_alerta_contexto(contexto: dict, anexar_pdf: bool = True) -> dict:
    """
    Organiza todas as violações em P2, impactos no Rio Piracicaba (P3 vs P4) e metas
    de eficiência da ETE a partir do contexto retornado por obter_contexto_relatorio().
    """
    laudo = contexto['laudo']
    alertas_brutos = contexto.get('alertas') or []
    impactos_rio = contexto.get('impactos_rio') or []
    eficiencias = contexto.get('eficiencias') or []

    alertas_p2 = []
    for item in alertas_brutos:
        val_txt = ler_campo(item, 'valor_texto')
        val_num = ler_campo(item, 'valor_medido')
        valor_exibicao = val_txt if val_txt else (str(val_num) if val_num is not None else 'Sem Dados')
        alertas_p2.append({
            'parametro': ler_campo(item, 'parametro', 'Parâmetro'),
            'valor_exibicao': valor_exibicao,
            'unidade': ler_campo(item, 'unidade', '') or '',
            'norma_violada': ler_campo(item, 'norma_violada') or 'Norma aplicável',
            'norma_mais_restritiva': ler_campo(item, 'norma_mais_restritiva') or 'Limite Legal',
            'mensagem': ler_campo(item, 'alerta') or 'Parâmetro fora do limite legal.',
        })

    alertas_rio = [i for i in impactos_rio if i.get('status_rio') == 'Alerta de Impacto']
    atencoes_rio = [i for i in impactos_rio if i.get('status_rio') == 'Atenção']

    eficiencias_abaixo_meta = []
    for ef in eficiencias:
        if ler_campo(ef, 'atingiu_meta') is False:
            eficiencias_abaixo_meta.append({
                'parametro': ler_campo(ef, 'parametro', ''),
                'entrada_p1': ler_campo(ef, 'entrada_p1'),
                'saida_p2': ler_campo(ef, 'saida_p2'),
                'unidade': ler_campo(ef, 'unidade', 'mg/L') or 'mg/L',
                'eficiencia_percentual': ler_campo(ef, 'eficiencia_percentual'),
                'avaliacao': ler_campo(ef, 'avaliacao', 'Não Conforme'),
            })

    total_p2 = len(alertas_p2)
    total_rio_critico = len(alertas_rio)
    total_rio_atencao = len(atencoes_rio)
    total_eficiencia_critica = len(eficiencias_abaixo_meta)
    total_criticos = total_p2 + total_rio_critico
    possui_alerta_critico = total_criticos > 0 or total_eficiencia_critica > 0
    possui_qualquer_alerta = possui_alerta_critico or total_rio_atencao > 0

    if possui_alerta_critico:
        severidade = 'CRÍTICO'
    elif total_rio_atencao > 0:
        severidade = 'ATENÇÃO'
    else:
        severidade = 'INFORMATIVO'

    campanha_mes = str(laudo.campanha_mes or 'Sem Campanha')
    codigo_laudo = str(laudo.codigo_laudo or 'LAUDO')
    data_coleta_str = (
        laudo.data_coleta.strftime('%d/%m/%Y')
        if hasattr(laudo.data_coleta, 'strftime')
        else str(laudo.data_coleta)
    )

    if total_p2 > 0 and total_rio_critico > 0:
        assunto = (
            f"[ALERTA CRÍTICO - Fluens] {total_p2} não conformidade(s) em P2 e "
            f"{total_rio_critico} alerta(s) no Rio - {campanha_mes} ({codigo_laudo})"
        )
    elif total_p2 > 0:
        assunto = (
            f"[ALERTA CRÍTICO - Fluens] {total_p2} não conformidade(s) em P2 - "
            f"{campanha_mes} ({codigo_laudo})"
        )
    elif total_rio_critico > 0:
        assunto = (
            f"[ALERTA CRÍTICO - Fluens] {total_rio_critico} impacto(s) no Rio Piracicaba - "
            f"{campanha_mes} ({codigo_laudo})"
        )
    elif total_eficiencia_critica > 0:
        assunto = (
            f"[ALERTA CRÍTICO - Fluens] Eficiência da ETE abaixo da meta - "
            f"{campanha_mes} ({codigo_laudo})"
        )
    elif total_rio_atencao > 0:
        assunto = (
            f"[ATENÇÃO AMBIENTAL - Fluens] {total_rio_atencao} aviso(s) no Rio Piracicaba - "
            f"{campanha_mes} ({codigo_laudo})"
        )
    else:
        assunto = (
            f"[RESUMO AMBIENTAL - Fluens] Laudo sem violações - "
            f"{campanha_mes} ({codigo_laudo})"
        )

    return {
        'codigo_laudo': codigo_laudo,
        'campanha_mes': campanha_mes,
        'data_coleta_str': data_coleta_str,
        'unidade_monitorada': laudo.unidade_monitorada or 'ETE Industrial',
        'corpo_receptor': laudo.corpo_receptor or 'Rio Piracicaba (Classe 2)',
        'laboratorio': laudo.laboratorio or 'Laboratório Acreditado',
        'data_emissao': contexto.get('data_emissao') or datetime.now().strftime('%d/%m/%Y às %H:%M'),
        'total_medicoes_p2': len(contexto.get('medicoes_p2') or []),
        'alertas_p2': alertas_p2,
        'alertas_rio': alertas_rio,
        'atencoes_rio': atencoes_rio,
        'eficiencias_abaixo_meta': eficiencias_abaixo_meta,
        'total_p2': total_p2,
        'total_rio_critico': total_rio_critico,
        'total_rio_atencao': total_rio_atencao,
        'total_eficiencia_critica': total_eficiencia_critica,
        'total_criticos': total_criticos,
        'possui_alerta_critico': possui_alerta_critico,
        'possui_qualquer_alerta': possui_qualquer_alerta,
        'severidade': severidade,
        'assunto': _limpar_cabecalho(assunto, max_len=240),
        'anexar_pdf': bool(anexar_pdf),
    }


def _montar_texto_plano(resumo: dict) -> str:
    linhas = [
        f"FLUENS - SISTEMA DE AVALIAÇÃO AMBIENTAL ({resumo['severidade']})",
        "=" * 64,
        f"Laudo: {resumo['codigo_laudo']}",
        f"Campanha: {resumo['campanha_mes']} | Coleta: {resumo['data_coleta_str']}",
        f"Unidade: {resumo['unidade_monitorada']}",
        f"Corpo Receptor: {resumo['corpo_receptor']}",
        f"Laboratório: {resumo['laboratorio']}",
        "",
        "RESUMO DA AVALIAÇÃO:",
        f"- Não conformidades em P2 (Efluente Tratado): {resumo['total_p2']}",
        f"- Alertas críticos no Rio Piracicaba (P4): {resumo['total_rio_critico']}",
        f"- Avisos de atenção no Rio (P3 vs P4): {resumo['total_rio_atencao']}",
        f"- Eficiências da ETE abaixo da meta: {resumo['total_eficiencia_critica']}",
        "",
    ]

    if resumo['alertas_p2']:
        linhas.append("NÃO CONFORMIDADES NO EFLUENTE TRATADO (P2):")
        for item in resumo['alertas_p2']:
            linhas.append(
                f"  * {item['parametro']}: {item['valor_exibicao']} {item['unidade']} "
                f"[{item['norma_violada']}]"
            )
            linhas.append(f"    Detalhe: {item['mensagem']}")
        linhas.append("")

    if resumo['alertas_rio'] or resumo['atencoes_rio']:
        linhas.append("IMPACTO E AVISOS NO CORPO RECEPTOR (RIO PIRACICABA - P3 vs P4):")
        for item in resumo['alertas_rio'] + resumo['atencoes_rio']:
            linhas.append(
                f"  * {item['parametro']} [{item['status_rio']}]: "
                f"P3 = {item['montante_p3']} -> P4 = {item['jusante_p4']} {item['unidade']} "
                f"(Classe 2: {item['limite_classe2']})"
            )
            if item.get('alerta_impacto'):
                linhas.append(f"    Detalhe: {item['alerta_impacto']}")
        linhas.append("")

    if resumo['eficiencias_abaixo_meta']:
        linhas.append("EFICIÊNCIA OPERACIONAL DA ETE ABAIXO DA META:")
        for ef in resumo['eficiencias_abaixo_meta']:
            linhas.append(
                f"  * {ef['parametro']}: {ef['eficiencia_percentual']}% "
                f"(P1 = {ef['entrada_p1']} -> P2 = {ef['saida_p2']} {ef['unidade']}) - {ef['avaliacao']}"
            )
        linhas.append("")

    if not resumo['possui_qualquer_alerta']:
        linhas.append(
            "Nenhuma não conformidade ou alerta de impacto foi detectado nesta campanha."
        )
        linhas.append("")

    if resumo['anexar_pdf']:
        linhas.append("O Laudo Técnico oficial em PDF segue anexado a este e-mail.")
    linhas.append(f"Emitido em {resumo['data_emissao']} pelo Fluens - Sistema de Avaliação Ambiental.")
    return "\n".join(linhas)


def renderizar_email_alerta(resumo: dict) -> tuple[str, str]:
    html = render_template('email_alerta.html', resumo=resumo)
    texto = _montar_texto_plano(resumo)
    return html, texto


def _nome_arquivo_pdf_seguro(laudo) -> str:
    data_str = (
        laudo.data_coleta.strftime('%Y%m%d')
        if hasattr(laudo.data_coleta, 'strftime')
        else datetime.now().strftime('%Y%m%d')
    )
    codigo_seguro = sanitizar_slug_arquivo(laudo.codigo_laudo, fallback='laudo')
    return f"relatorio_efluentes_{codigo_seguro}_{data_str}.pdf"


def _enviar_via_smtp(
    cfg: dict,
    destinatarios: list[str],
    assunto: str,
    html: str,
    texto: str,
    anexo_pdf: tuple[str, bytes] | None = None,
) -> None:
    """Dispara o e-mail utilizando servidor SMTP com suporte a STARTTLS ou SSL."""
    if not cfg['smtp_host']:
        raise ValueError("Servidor SMTP não configurado. Defina SMTP_HOST no arquivo .env.")

    msg = EmailMessage()
    msg['Subject'] = _limpar_cabecalho(assunto)
    msg['From'] = formataddr((cfg['remetente_nome'], cfg['remetente_email']))
    msg['To'] = ', '.join(destinatarios)
    msg.set_content(texto, subtype='plain', charset='utf-8')
    msg.add_alternative(html, subtype='html', charset='utf-8')

    if anexo_pdf is not None:
        nome_pdf, pdf_bytes = anexo_pdf
        msg.add_attachment(
            pdf_bytes,
            maintype='application',
            subtype='pdf',
            filename=_limpar_cabecalho(nome_pdf, max_len=150),
        )

    if cfg['smtp_use_ssl']:
        with smtplib.SMTP_SSL(
            cfg['smtp_host'],
            cfg['smtp_port'],
            timeout=cfg['timeout'],
            context=_SSL_CONTEXT,
        ) as servidor:
            if cfg['smtp_user'] and cfg['smtp_password']:
                servidor.login(cfg['smtp_user'], cfg['smtp_password'])
            servidor.send_message(msg)
    else:
        with smtplib.SMTP(cfg['smtp_host'], cfg['smtp_port'], timeout=cfg['timeout']) as servidor:
            servidor.ehlo()
            if cfg['smtp_use_tls']:
                servidor.starttls(context=_SSL_CONTEXT)
                servidor.ehlo()
            if cfg['smtp_user'] and cfg['smtp_password']:
                servidor.login(cfg['smtp_user'], cfg['smtp_password'])
            servidor.send_message(msg)


def _enviar_via_resend(
    cfg: dict,
    destinatarios: list[str],
    assunto: str,
    html: str,
    texto: str,
    anexo_pdf: tuple[str, bytes] | None = None,
) -> None:
    """Dispara o e-mail via API HTTPS da Resend (porta 443, útil quando redes bloqueiam SMTP)."""
    if not cfg['resend_api_key']:
        raise ValueError("Chave RESEND_API_KEY não configurada no arquivo .env.")

    payload = {
        'from': formataddr((cfg['remetente_nome'], cfg['remetente_email'])),
        'to': destinatarios,
        'subject': _limpar_cabecalho(assunto),
        'html': html,
        'text': texto,
    }
    if anexo_pdf is not None:
        nome_pdf, pdf_bytes = anexo_pdf
        payload['attachments'] = [{
            'filename': _limpar_cabecalho(nome_pdf, max_len=150),
            'content': base64.b64encode(pdf_bytes).decode('ascii'),
        }]

    req = urllib.request.Request(
        url='https://api.resend.com/emails',
        data=json.dumps(payload).encode('utf-8'),
        headers={
            'Authorization': f"Bearer {cfg['resend_api_key']}",
            'Content-Type': 'application/json',
            'User-Agent': 'Fluens-Alertas/1.0',
        },
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=cfg['timeout'], context=_SSL_CONTEXT) as resp:
            if resp.status >= 400:
                raise RuntimeError(f"Resend API retornou status HTTP {resp.status}.")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Falha na Resend API (HTTP {exc.code}). Verifique remetente e API key.") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("Não foi possível conectar à Resend API. Verifique a rede.") from exc


def _enviar_via_brevo(
    cfg: dict,
    destinatarios: list[str],
    assunto: str,
    html: str,
    texto: str,
    anexo_pdf: tuple[str, bytes] | None = None,
) -> None:
    """Dispara o e-mail via API HTTPS da Brevo (porta 443, alternativa sem bloqueio SMTP)."""
    if not cfg['brevo_api_key']:
        raise ValueError("Chave BREVO_API_KEY não configurada no arquivo .env.")

    payload = {
        'sender': {
            'name': cfg['remetente_nome'],
            'email': cfg['remetente_email'],
        },
        'to': [{'email': email_dest} for email_dest in destinatarios],
        'subject': _limpar_cabecalho(assunto),
        'htmlContent': html,
        'textContent': texto,
    }
    if anexo_pdf is not None:
        nome_pdf, pdf_bytes = anexo_pdf
        payload['attachment'] = [{
            'name': _limpar_cabecalho(nome_pdf, max_len=150),
            'content': base64.b64encode(pdf_bytes).decode('ascii'),
        }]

    req = urllib.request.Request(
        url='https://api.brevo.com/v3/smtp/email',
        data=json.dumps(payload).encode('utf-8'),
        headers={
            'api-key': cfg['brevo_api_key'],
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'User-Agent': 'Fluens-Alertas/1.0',
        },
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=cfg['timeout'], context=_SSL_CONTEXT) as resp:
            if resp.status >= 400:
                raise RuntimeError(f"Brevo API retornou status HTTP {resp.status}.")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Falha na Brevo API (HTTP {exc.code}). Verifique remetente e API key.") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("Não foi possível conectar à Brevo API. Verifique a rede.") from exc


def _executar_despacho(
    cfg: dict,
    destinatarios: list[str],
    assunto: str,
    html: str,
    texto: str,
    anexo_pdf: tuple[str, bytes] | None = None,
) -> str:
    """Roteia o envio do e-mail para o provedor ativo ou registra em modo simulação."""
    provedor = cfg['provedor_ativo']
    if provedor == 'smtp':
        _enviar_via_smtp(cfg, destinatarios, assunto, html, texto, anexo_pdf=anexo_pdf)
        return 'smtp'
    if provedor == 'resend':
        _enviar_via_resend(cfg, destinatarios, assunto, html, texto, anexo_pdf=anexo_pdf)
        return 'resend'
    if provedor == 'brevo':
        _enviar_via_brevo(cfg, destinatarios, assunto, html, texto, anexo_pdf=anexo_pdf)
        return 'brevo'

    obter_logger(_LOGGER).info(
        "[ALERTA EMAIL SIMULADO] Para=%s | Assunto=%s | AnexoPDF=%s",
        ', '.join(destinatarios),
        assunto,
        anexo_pdf[0] if anexo_pdf else 'não',
    )
    return 'simulacao'


def enviar_email_transacional(destinatario: str, assunto: str, html: str, texto: str) -> dict:
    """Envia um e-mail transacional único reaproveitando o provedor configurado (SMTP, Resend, Brevo ou Simulação)."""
    validos, invalidos = validar_e_normalizar_destinatarios(destinatario)
    if not validos or invalidos:
        raise ValueError("Endereço de e-mail do destinatário é inválido.")

    cfg = carregar_configuracao_email()
    assunto_limpo = _limpar_cabecalho(assunto, max_len=240)
    modo = _executar_despacho(
        cfg=cfg,
        destinatarios=[validos[0]],
        assunto=assunto_limpo,
        html=html,
        texto=texto,
        anexo_pdf=None,
    )
    return {'enviado': True, 'modo': modo, 'destinatario': validos[0]}


def enviar_alerta_laudo(
    codigo_laudo: str,
    destinatarios_raw=None,
    anexar_pdf: bool = True,
    apenas_se_houver_alerta: bool = False,
) -> dict:
    """
    Monta e dispara um e-mail de alerta ambiental para um laudo carregado na sessão atual.
    Suporta envio manual (com destinatários informados) ou uso dos destinatários padrão do .env.
    """
    cfg = carregar_configuracao_email()
    tem_dest_informado = (
        (isinstance(destinatarios_raw, str) and bool(destinatarios_raw.strip()))
        or (isinstance(destinatarios_raw, (list, tuple, set)) and len(destinatarios_raw) > 0)
        or (
            destinatarios_raw is not None
            and not isinstance(destinatarios_raw, (str, list, tuple, set))
            and bool(str(destinatarios_raw).strip())
        )
    )
    origem_dest = destinatarios_raw if tem_dest_informado else cfg['destinatarios_padrao_raw']
    destinatarios, invalidos = validar_e_normalizar_destinatarios(origem_dest)

    if invalidos:
        lista_inv = ', '.join(invalidos[:5])
        raise ValueError(f"Endereço(s) de e-mail inválido(s): {lista_inv}.")
    if not destinatarios:
        raise ValueError(
            "Informe ao menos um e-mail de destino ou configure ALERTA_EMAIL_DESTINATARIOS no arquivo .env."
        )

    contexto = obter_contexto_relatorio(codigo_laudo)
    resumo = montar_resumo_alerta_contexto(contexto, anexar_pdf=anexar_pdf)

    if apenas_se_houver_alerta and not resumo['possui_qualquer_alerta']:
        return {
            'sucesso': True,
            'enviado': False,
            'modo': cfg['provedor_ativo'],
            'destinatarios': destinatarios,
            'assunto': resumo['assunto'],
            'anexou_pdf': False,
            'mensagem': 'Nenhuma violação ou aviso encontrado para disparo automático.',
            'resumo': resumo,
        }

    html, texto = renderizar_email_alerta(resumo)
    anexo_pdf = None
    if anexar_pdf:
        pdf_buffer = gerar_pdf_relatorio(contexto)
        anexo_pdf = (_nome_arquivo_pdf_seguro(contexto['laudo']), pdf_buffer.getvalue())

    modo_usado = _executar_despacho(
        cfg,
        destinatarios,
        resumo['assunto'],
        html,
        texto,
        anexo_pdf=anexo_pdf,
    )

    anexo_txt = " com laudo PDF anexado" if anexo_pdf else ""
    if modo_usado == 'simulacao':
        mensagem = (
            f"Modo simulação: alerta do laudo '{codigo_laudo}' preparado para "
            f"{', '.join(destinatarios)}{anexo_txt}. Configure SMTP ou Resend/Brevo no .env para envio real."
        )
    else:
        rotulo = _ROTULOS_PROVEDOR.get(modo_usado, modo_usado.upper())
        mensagem = (
            f"Alerta ambiental do laudo '{codigo_laudo}' enviado via {rotulo} para "
            f"{', '.join(destinatarios)}{anexo_txt}."
        )

    return {
        'sucesso': True,
        'enviado': True,
        'modo': modo_usado,
        'destinatarios': destinatarios,
        'assunto': resumo['assunto'],
        'anexou_pdf': anexo_pdf is not None,
        'mensagem': mensagem,
        'resumo': resumo,
    }


def _despachar_em_segundo_plano(
    cfg: dict,
    destinatarios: list[str],
    pacotes: list[dict],
) -> None:
    """Executa entregas de rede em worker separado usando apenas dados já serializados."""
    for pacote in pacotes:
        try:
            _executar_despacho(
                cfg,
                destinatarios,
                pacote['assunto'],
                pacote['html'],
                pacote['texto'],
                anexo_pdf=pacote['anexo_pdf'],
            )
        except Exception:
            _LOGGER.exception(
                "Falha ao enviar alerta automático em segundo plano para o laudo %r.",
                pacote['codigo_laudo'],
            )


def disparar_alertas_automaticos_importacao(resultado: dict, assincrono: bool = True) -> dict:
    """
    Verifica as campanhas recém-importadas e, se ALERTA_EMAIL_AUTO=true, prepara e
    dispara alertas automáticos para campanhas com não conformidade ou impacto no rio.
    Limita o volume por importação e nunca propaga erro para não interromper o upload.
    """
    cfg = carregar_configuracao_email()
    retorno_base = {
        'ativo': cfg['auto_disparo'],
        'modo': cfg['provedor_ativo'],
        'disparados': 0,
        'campanhas': [],
    }
    if not cfg['auto_disparo'] or not isinstance(resultado, dict):
        return retorno_base

    try:
        destinatarios, invalidos = validar_e_normalizar_destinatarios(cfg['destinatarios_padrao_raw'])
    except ValueError as exc:
        obter_logger(_LOGGER).warning("Disparo automático ignorado: %s", exc)
        return retorno_base

    if invalidos or not destinatarios:
        obter_logger(_LOGGER).warning(
            "ALERTA_EMAIL_AUTO ativo, mas ALERTA_EMAIL_DESTINATARIOS não possui destinatários válidos."
        )
        return retorno_base

    pacotes_prontos = []
    relatorios_por_mes = resultado.get('relatorios_por_mes') or {}

    for dados_mes in relatorios_por_mes.values():
        if len(pacotes_prontos) >= _MAX_ALERTAS_AUTO_POR_IMPORTACAO:
            obter_logger(_LOGGER).warning(
                "Limite de %d alertas automáticos por importação atingido; campanhas extras foram omitidas.",
                _MAX_ALERTAS_AUTO_POR_IMPORTACAO,
            )
            break
        codigo_laudo = dados_mes.get('codigo_laudo') if isinstance(dados_mes, dict) else None
        if not codigo_laudo:
            continue
        try:
            contexto = obter_contexto_relatorio(codigo_laudo)
            resumo = montar_resumo_alerta_contexto(contexto, anexar_pdf=cfg['auto_anexar_pdf'])
            deve_disparar = resumo['possui_alerta_critico'] or (
                cfg['incluir_atencao_rio'] and resumo['total_rio_atencao'] > 0
            )
            if not deve_disparar:
                continue

            html, texto = renderizar_email_alerta(resumo)
            anexo_pdf = None
            if cfg['auto_anexar_pdf']:
                pdf_buffer = gerar_pdf_relatorio(contexto)
                anexo_pdf = (_nome_arquivo_pdf_seguro(contexto['laudo']), pdf_buffer.getvalue())

            pacotes_prontos.append({
                'codigo_laudo': codigo_laudo,
                'assunto': resumo['assunto'],
                'html': html,
                'texto': texto,
                'anexo_pdf': anexo_pdf,
            })
        except Exception:
            obter_logger(_LOGGER).exception(
                "Erro ao preparar alerta automático para o laudo %r.",
                codigo_laudo,
            )

    if not pacotes_prontos:
        return retorno_base

    if assincrono and cfg['provedor_ativo'] != 'simulacao':
        _EMAIL_EXECUTOR.submit(_despachar_em_segundo_plano, cfg, destinatarios, pacotes_prontos)
    else:
        _despachar_em_segundo_plano(cfg, destinatarios, pacotes_prontos)

    codigos = [p['codigo_laudo'] for p in pacotes_prontos]
    retorno_base['disparados'] = len(codigos)
    retorno_base['campanhas'] = codigos

    if has_request_context():
        if cfg['provedor_ativo'] == 'simulacao':
            flash(
                f"Alerta automático (modo simulação) preparado para {len(codigos)} campanha(s) "
                f"com não conformidade ou aviso ({', '.join(destinatarios)}).",
                'success',
            )
        else:
            rotulo = _ROTULOS_PROVEDOR.get(cfg['provedor_ativo'], cfg['provedor_ativo'].upper())
            flash(
                f"Alerta automático via {rotulo} disparado para {len(destinatarios)} destinatário(s) "
                f"referente a {len(codigos)} campanha(s) com alerta ambiental.",
                'success',
            )

    return retorno_base

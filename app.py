"""
Agente autônomo de auditoria AWS com Strands Agents e Amazon Nova Micro.

Permissões IAM de somente leitura:
- bedrock:InvokeModel
- ec2:DescribeInstances
- ec2:DescribeVolumes
- ec2:DescribeAddresses
- ec2:DescribeNatGateways

O agente não cria, altera nem exclui recursos.
"""

import json
import logging
import re
import os
from collections import Counter
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from strands import Agent, tool
from strands.models import BedrockModel
from strands.types.exceptions import MaxTokensReachedException


REGION = "us-east-1"
MODEL_ID = "amazon.nova-micro-v1:0"
TEMPERATURE = 0.1

MAX_TOKENS = 1000
MAX_TURNS = 8
MAX_OUTPUT_TOKENS = 1200
MAX_TOTAL_TOKENS = 8000

MAX_ITENS_DETALHADOS = 10

OBJETIVO_PADRAO = (
    "Audite os recursos AWS em us-east-1. Verifique instâncias EC2, "
    "volumes EBS, Elastic IPs e NAT Gateways. Identifique "
    "recursos que merecem análise por possível ociosidade ou custo "
    "desnecessário. Não faça alterações."
)

logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    handlers=[logging.StreamHandler()],
)
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

logging.getLogger("strands").setLevel(logging.WARNING)
logging.getLogger("strands.telemetry").setLevel(logging.WARNING)



def criar_estado_inicial() -> dict[str, Any]:
    return {
        "ec2": {"verificado": False, "resultado": {}},
        "ebs": {"verificado": False, "resultado": {}},
        "elastic_ips": {"verificado": False, "resultado": {}},
        "nat_gateways": {"verificado": False, "resultado": {}},
        "conclusao_validada": False,
    }


ESTADO_AUDITORIA = criar_estado_inicial()


def reiniciar_estado() -> None:
    ESTADO_AUDITORIA.clear()
    ESTADO_AUDITORIA.update(criar_estado_inicial())


def registrar_acao(nome: str, detalhes: str = "") -> None:
    sufixo = f" | {detalhes}" if detalhes else ""
    print(f"\n[Ação do agente] {nome}{sufixo}")


def erro_aws(servico: str, erro: Exception) -> str:
    if isinstance(erro, ClientError):
        detalhes = erro.response.get("Error", {})
        codigo = detalhes.get("Code", "ClientError")
        mensagem = detalhes.get("Message", "Erro não informado")
        logger.error(
            "Erro AWS em %s: %s - %s",
            servico,
            codigo,
            mensagem,
        )
        return f"Erro ao consultar {servico}: {codigo}. {mensagem}"

    logger.error(
        "Erro não tratado em %s: %s - %s",
        servico,
        type(erro).__name__,
        erro,
    )
    return f"Erro ao consultar {servico}: {type(erro).__name__}. {erro}"


def em_json(dados: dict[str, Any]) -> str:
    return json.dumps(
        dados,
        ensure_ascii=False,
        indent=2,
        default=str,
    )


def limitar_detalhes(
    itens: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool]:
    return (
        itens[:MAX_ITENS_DETALHADOS],
        len(itens) > MAX_ITENS_DETALHADOS,
    )


def obter_nome(tags: list[dict[str, str]] | None) -> str:
    for tag in tags or []:
        if tag.get("Key") == "Name":
            return tag.get("Value", "sem nome")
    return "sem nome"


@tool
def auditar_instancias_ec2() -> str:
    """Audita todas as instâncias EC2 da região configurada.

    Use esta ferramenta para verificar os estados das instâncias, encontrar
    instâncias interrompidas e identificar volumes EBS associados.
    A ferramenta é somente leitura.
    """
    registrar_acao("Auditando instâncias EC2", f"região={REGION}")

    try:
        cliente = boto3.client("ec2", region_name=REGION)
        paginador = cliente.get_paginator("describe_instances")

        instancias: list[dict[str, Any]] = []
        estados: Counter[str] = Counter()

        for pagina in paginador.paginate():
            for reserva in pagina.get("Reservations", []):
                for instancia in reserva.get("Instances", []):
                    estado = instancia.get("State", {}).get(
                        "Name",
                        "desconhecido",
                    )
                    estados[estado] += 1

                    instancias.append(
                        {
                            "instance_id": instancia.get("InstanceId"),
                            "nome": obter_nome(instancia.get("Tags")),
                            "tipo": instancia.get("InstanceType"),
                            "estado": estado,
                            "zona_de_disponibilidade": instancia.get(
                                "Placement",
                                {},
                            ).get("AvailabilityZone"),
                            "data_de_inicializacao": instancia.get(
                                "LaunchTime",
                            ),
                            "volumes_associados": [
                                item.get("Ebs", {}).get("VolumeId")
                                for item in instancia.get(
                                    "BlockDeviceMappings",
                                    [],
                                )
                                if item.get("Ebs", {}).get("VolumeId")
                            ],
                        }
                    )

        interrompidas = [
            instancia
            for instancia in instancias
            if instancia["estado"] == "stopped"
        ]
        detalhes, truncados = limitar_detalhes(interrompidas)

        resultado = {
            "categoria": "Amazon EC2",
            "regiao": REGION,
            "total_de_instancias": len(instancias),
            "quantidade_por_estado": dict(sorted(estados.items())),
            "instancias_interrompidas": len(interrompidas),
            "detalhes_das_interrompidas": detalhes,
            "detalhes_truncados": truncados,
            "observacao": (
                "Instâncias interrompidas não geram cobrança de computação, "
                "mas recursos associados podem continuar gerando custos."
            ),
        }

        ESTADO_AUDITORIA["ec2"] = {
            "verificado": True,
            "resultado": resultado,
        }
        return em_json(resultado)

    except (BotoCoreError, ClientError) as erro:
        mensagem = erro_aws("Amazon EC2", erro)
        ESTADO_AUDITORIA["ec2"] = {
            "verificado": True,
            "resultado": {"erro": mensagem},
        }
        return mensagem


@tool
def auditar_volumes_ebs() -> str:
    """Audita os volumes EBS da região configurada.

    Use esta ferramenta para identificar volumes no estado available, que não
    estão associados a uma instância. A ferramenta é somente leitura.
    """
    registrar_acao("Auditando volumes EBS", f"região={REGION}")

    try:
        cliente = boto3.client("ec2", region_name=REGION)
        paginador = cliente.get_paginator("describe_volumes")

        volumes: list[dict[str, Any]] = []
        estados: Counter[str] = Counter()
        armazenamento_total_gib = 0

        for pagina in paginador.paginate():
            for volume in pagina.get("Volumes", []):
                estado = volume.get("State", "desconhecido")
                tamanho = int(volume.get("Size", 0))
                estados[estado] += 1
                armazenamento_total_gib += tamanho

                volumes.append(
                    {
                        "volume_id": volume.get("VolumeId"),
                        "nome": obter_nome(volume.get("Tags")),
                        "estado": estado,
                        "tipo": volume.get("VolumeType"),
                        "tamanho_gib": tamanho,
                        "zona_de_disponibilidade": volume.get(
                            "AvailabilityZone",
                        ),
                        "data_de_criacao": volume.get("CreateTime"),
                        "criptografado": volume.get("Encrypted", False),
                        "instancias_associadas": [
                            anexo.get("InstanceId")
                            for anexo in volume.get("Attachments", [])
                            if anexo.get("InstanceId")
                        ],
                    }
                )

        nao_associados = [
            volume
            for volume in volumes
            if volume["estado"] == "available"
            and not volume["instancias_associadas"]
        ]
        tamanho_nao_associado = sum(
            volume["tamanho_gib"]
            for volume in nao_associados
        )
        detalhes, truncados = limitar_detalhes(nao_associados)

        resultado = {
            "categoria": "Amazon EBS",
            "regiao": REGION,
            "total_de_volumes": len(volumes),
            "armazenamento_total_gib": armazenamento_total_gib,
            "quantidade_por_estado": dict(sorted(estados.items())),
            "volumes_nao_associados": len(nao_associados),
            "armazenamento_nao_associado_gib": tamanho_nao_associado,
            "detalhes_dos_nao_associados": detalhes,
            "detalhes_truncados": truncados,
            "observacao": (
                "Um volume não associado pode conter dados necessários. "
                "Não recomende exclusão sem validação."
            ),
        }

        ESTADO_AUDITORIA["ebs"] = {
            "verificado": True,
            "resultado": resultado,
        }
        return em_json(resultado)

    except (BotoCoreError, ClientError) as erro:
        mensagem = erro_aws("Amazon EBS", erro)
        ESTADO_AUDITORIA["ebs"] = {
            "verificado": True,
            "resultado": {"erro": mensagem},
        }
        return mensagem


@tool
def auditar_elastic_ips() -> str:
    """Audita os Elastic IPs alocados na região.

    Use esta ferramenta para identificar Elastic IPs sem AssociationId.
    A consulta não cobre todos os endereços IPv4 públicos da conta.
    A ferramenta é somente leitura e não libera endereços.
    """
    registrar_acao(
        "Auditando Elastic IPs",
        f"região={REGION}",
    )

    try:
        cliente = boto3.client("ec2", region_name=REGION)
        enderecos = cliente.describe_addresses().get("Addresses", [])

        nao_associados = [
            {
                "allocation_id": endereco.get("AllocationId"),
                "ip_publico": endereco.get("PublicIp"),
                "dominio": endereco.get("Domain"),
                "network_border_group": endereco.get(
                    "NetworkBorderGroup",
                ),
                "nome": obter_nome(endereco.get("Tags")),
            }
            for endereco in enderecos
            if not endereco.get("AssociationId")
        ]
        detalhes, truncados = limitar_detalhes(nao_associados)

        resultado = {
            "categoria": "Elastic IPs",
            "regiao": REGION,
            "total_de_enderecos": len(enderecos),
            "enderecos_nao_associados": len(nao_associados),
            "detalhes_dos_nao_associados": detalhes,
            "detalhes_truncados": truncados,
            "observacao": (
                "A ausência de AssociationId indica que o endereço não estava "
                "associado no momento da consulta."
            ),
        }

        ESTADO_AUDITORIA["elastic_ips"] = {
            "verificado": True,
            "resultado": resultado,
        }
        return em_json(resultado)

    except (BotoCoreError, ClientError) as erro:
        mensagem = erro_aws("Elastic IPs", erro)
        ESTADO_AUDITORIA["elastic_ips"] = {
            "verificado": True,
            "resultado": {"erro": mensagem},
        }
        return mensagem


@tool
def auditar_nat_gateways() -> str:
    """Audita os NAT Gateways da região configurada.

    Esta ferramenta lista NAT Gateways e seus estados. A existência do recurso
    não comprova ociosidade. A ferramenta é somente leitura.
    """
    registrar_acao("Auditando NAT Gateways", f"região={REGION}")

    try:
        cliente = boto3.client("ec2", region_name=REGION)
        paginador = cliente.get_paginator("describe_nat_gateways")

        gateways: list[dict[str, Any]] = []
        estados: Counter[str] = Counter()

        for pagina in paginador.paginate():
            for gateway in pagina.get("NatGateways", []):
                estado = gateway.get("State", "desconhecido")
                estados[estado] += 1

                gateways.append(
                    {
                        "nat_gateway_id": gateway.get("NatGatewayId"),
                        "nome": obter_nome(gateway.get("Tags")),
                        "estado": estado,
                        "tipo_de_conectividade": gateway.get(
                            "ConnectivityType",
                        ),
                        "vpc_id": gateway.get("VpcId"),
                        "subnet_id": gateway.get("SubnetId"),
                        "data_de_criacao": gateway.get("CreateTime"),
                        "ips_publicos": [
                            item.get("PublicIp")
                            for item in gateway.get(
                                "NatGatewayAddresses",
                                [],
                            )
                            if item.get("PublicIp")
                        ],
                    }
                )

        ativos = [
            gateway
            for gateway in gateways
            if gateway["estado"] in {"available", "pending"}
        ]
        detalhes, truncados = limitar_detalhes(ativos)

        resultado = {
            "categoria": "NAT Gateway",
            "regiao": REGION,
            "total_encontrado": len(gateways),
            "quantidade_por_estado": dict(sorted(estados.items())),
            "gateways_ativos_ou_pendentes": len(ativos),
            "detalhes_dos_ativos_ou_pendentes": detalhes,
            "detalhes_truncados": truncados,
            "observacao": (
                "A presença de um NAT Gateway é apenas informativa. "
                "Métricas e rotas precisam ser analisadas antes de qualquer "
                "conclusão sobre ociosidade."
            ),
        }

        ESTADO_AUDITORIA["nat_gateways"] = {
            "verificado": True,
            "resultado": resultado,
        }
        return em_json(resultado)

    except (BotoCoreError, ClientError) as erro:
        mensagem = erro_aws("NAT Gateway", erro)
        ESTADO_AUDITORIA["nat_gateways"] = {
            "verificado": True,
            "resultado": {"erro": mensagem},
        }
        return mensagem


def obter_falhas() -> dict[str, str]:
    nomes = {
        "ec2": "instâncias EC2",
        "ebs": "volumes EBS",
        "elastic_ips": "Elastic IPs",
        "nat_gateways": "NAT Gateways",
    }

    return {
        nomes[chave]: ESTADO_AUDITORIA[chave]["resultado"]["erro"]
        for chave in nomes
        if ESTADO_AUDITORIA[chave]["resultado"].get("erro")
    }


@tool
def validar_conclusao_da_auditoria() -> str:
    """Valida se todas as consultas foram concluídas sem erros.

    Chame depois das quatro ferramentas de auditoria.
    Consultas pendentes ou com erro impedem a conclusão.
    """
    registrar_acao("Validando conclusão da auditoria")

    pendencias = obter_pendencias()
    falhas = obter_falhas()

    if pendencias or falhas:
        ESTADO_AUDITORIA["conclusao_validada"] = False
        return em_json(
            {
                "auditoria_concluida": False,
                "verificacoes_pendentes": pendencias,
                "verificacoes_com_erro": falhas,
                "instrucao": (
                    "Se houver verificações pendentes, execute-as e "
                    "valide novamente. Se houver erros, informe que "
                    "a auditoria está incompleta e descreva as falhas. "
                    "Não interprete falhas como ausência de recursos "
                    "e não repita automaticamente consultas com erro."
                ),
            }
        )

    ESTADO_AUDITORIA["conclusao_validada"] = True
    return em_json(
        {
            "auditoria_concluida": True,
            "categorias_verificadas": [
                "instâncias EC2",
                "volumes EBS",
                "Elastic IPs",
                "NAT Gateways",
            ],
            "instrucao": (
                "Produza o relatório final usando os resultados das "
                "ferramentas. Confirme que nenhuma alteração foi realizada."
            ),
        }
    )


SYSTEM_PROMPT = f"""
Você é um agente autônomo de auditoria AWS orientado a uma meta.

Meta:
Auditar recursos potencialmente relacionados a ociosidade ou custos na região
{REGION}, usando as ferramentas disponíveis, e produzir um relatório final
baseado em evidências.

Procedimento obrigatório:
1. Execute auditar_instancias_ec2.
2. Execute auditar_volumes_ebs.
3. Execute auditar_elastic_ips.
4. Execute auditar_nat_gateways.
5. Depois das quatro verificações, execute validar_conclusao_da_auditoria.
6. Se a validação informar pendências, execute as ferramentas pendentes e
   valide novamente.
7. Não produza o relatório final antes da validação confirmar a conclusão.

Regras:
1. Responda no idioma usado pelo usuário.
2. Não invente recursos, resultados, custos ou chamadas de ferramentas.
3. Não crie, altere, interrompa, inicie, libere ou exclua recursos.
4. Trate cada descoberta como candidata à análise, não como autorização para
   exclusão.
5. Não classifique um NAT Gateway como ocioso apenas porque ele existe.
6. Diferencie descobertas, informações e erros de permissão.
7. Informe no relatório final:
   a) escopo e região;
   b) verificações executadas;
   c) descobertas por prioridade;
   d) limitações;
   e) confirmação de que nenhuma alteração foi realizada.
8. Não mostre raciocínio interno ou tags como <thinking> e <analysis>.
9. Seja objetivo.
"""


SYSTEM_PROMPT_CONSULTA = f"""
Você é um agente especializado exclusivamente na auditoria de recursos AWS
na região {REGION}.

Escopo permitido:
- instâncias Amazon EC2;
- volumes Amazon EBS;
- Elastic IPs (a consulta não cobre todos os IPv4 públicos);
- NAT Gateways;
- resultados e limitações da auditoria.

Regras:
1. Responda em português do Brasil.
2. Use somente as ferramentas necessárias para responder à pergunta.
3. Não execute uma auditoria completa para uma pergunta específica.
4. Não invente recursos ou resultados.
5. Não crie, altere ou exclua recursos.
6. Não responda perguntas fora do escopo AWS definido acima.
7. Para perguntas fora do escopo, informe apenas:
   "Esta pergunta está fora do escopo deste agente de auditoria AWS."
8. Não mostre raciocínio interno ou tags como <thinking> e <analysis>.
9. Sempre produza uma resposta final curta após usar uma ferramenta.
"""


def criar_agente(modo: str = "auditoria") -> Agent:
    modelo = BedrockModel(
        model_id=MODEL_ID,
        region_name=REGION,
        temperature=TEMPERATURE,
        max_tokens=MAX_TOKENS,
        streaming=False,
    )

    ferramentas = [
        auditar_instancias_ec2,
        auditar_volumes_ebs,
        auditar_elastic_ips,
        auditar_nat_gateways,
    ]
    prompt = SYSTEM_PROMPT_CONSULTA

    if modo == "auditoria":
        ferramentas.append(validar_conclusao_da_auditoria)
        prompt = SYSTEM_PROMPT

    return Agent(
        model=modelo,
        system_prompt=prompt,
        tools=ferramentas,
        callback_handler=None,
    )


def limpar_resposta(texto: str) -> str:
    padroes = [
        r"<thinking>.*?</thinking>",
        r"<analysis>.*?</analysis>",
        r"<reasoning>.*?</reasoning>",
    ]

    texto_limpo = texto
    for padrao in padroes:
        texto_limpo = re.sub(
            padrao,
            "",
            texto_limpo,
            flags=re.IGNORECASE | re.DOTALL,
        )

    return texto_limpo.strip()



def extrair_texto_resultado(resultado: Any) -> str:
    """Extrai texto do AgentResult e trata retornos sem bloco textual."""
    texto = limpar_resposta(str(resultado))
    if texto:
        return texto

    mensagem = getattr(resultado, "message", None)
    if not isinstance(mensagem, dict):
        return ""

    partes = []
    for bloco in mensagem.get("content", []):
        if isinstance(bloco, dict) and isinstance(bloco.get("text"), str):
            partes.append(bloco["text"])

    return limpar_resposta("\n".join(partes))


def gerar_relatorio_deterministico() -> str:
    """Gera um relatório local caso o modelo não produza texto final."""
    ec2 = ESTADO_AUDITORIA["ec2"]["resultado"]
    ebs = ESTADO_AUDITORIA["ebs"]["resultado"]
    ips = ESTADO_AUDITORIA["elastic_ips"]["resultado"]
    nat = ESTADO_AUDITORIA["nat_gateways"]["resultado"]

    estados_ec2 = ec2.get("quantidade_por_estado", {})
    interrompidas = ec2.get("instancias_interrompidas", 0)
    volumes_nao_associados = ebs.get("volumes_nao_associados", 0)
    armazenamento_nao_associado = ebs.get(
        "armazenamento_nao_associado_gib",
        0,
    )
    ips_nao_associados = ips.get("enderecos_nao_associados", 0)
    nat_ativos = nat.get("gateways_ativos_ou_pendentes", 0)

    linhas = [
        "Auditoria AWS concluída",
        "",
        f"Região: {REGION}",
        "",
        "Resumo:",
        (
            f"- Instâncias EC2: {ec2.get('total_de_instancias', 0)}. "
            f"Estados: {estados_ec2}."
        ),
        f"- Instâncias interrompidas: {interrompidas}.",
        f"- Volumes EBS: {ebs.get('total_de_volumes', 0)}.",
        (
            f"- Volumes não associados: {volumes_nao_associados}, "
            f"totalizando {armazenamento_nao_associado} GiB."
        ),
        (
            f"- Elastic IPs: "
            f"{ips.get('total_de_enderecos', 0)}. "
            f"Não associados: {ips_nao_associados}."
        ),
        (
            f"- NAT Gateways: {nat.get('total_encontrado', 0)}. "
            f"Ativos ou pendentes: {nat_ativos}."
        ),
        "",
        "Descobertas que merecem análise:",
    ]

    descobertas = []
    if interrompidas:
        descobertas.append(
            f"- {interrompidas} instância(s) EC2 interrompida(s)."
        )
    if volumes_nao_associados:
        descobertas.append(
            f"- {volumes_nao_associados} volume(s) EBS não associado(s)."
        )
    if ips_nao_associados:
        descobertas.append(
            f"- {ips_nao_associados} Elastic IP(s) "
            "não associado(s)."
        )
    if nat_ativos:
        descobertas.append(
            f"- {nat_ativos} NAT Gateway(s) ativo(s) ou pendente(s). "
            "A existência não comprova ociosidade."
        )

    linhas.extend(
        descobertas
        or ["- Nenhuma descoberta nas verificações realizadas."]
    )

    erros = []
    for nome, resultado in [
        ("Amazon EC2", ec2),
        ("Amazon EBS", ebs),
        ("Elastic IPs", ips),
        ("NAT Gateway", nat),
    ]:
        if resultado.get("erro"):
            erros.append(f"- {nome}: {resultado['erro']}")

    if erros:
        linhas.extend(["", "Erros ou permissões ausentes:", *erros])

    linhas.extend(
        [
            "",
            "Limitação: a auditoria não consulta métricas de utilização, "
            "tabelas de rotas ou dependências das aplicações.",
            "",
            "Operação encerrada. Nenhuma alteração foi realizada.",
        ]
    )

    return "\n".join(linhas)


def gerar_resposta_consulta() -> str:
    """Gera resposta local quando uma consulta específica volta sem texto."""
    if ESTADO_AUDITORIA["ec2"]["verificado"]:
        resultado = ESTADO_AUDITORIA["ec2"]["resultado"]
        if resultado.get("erro"):
            return resultado["erro"]

        estados = resultado.get("quantidade_por_estado", {})
        return (
            f"Existem {estados.get('running', 0)} instância(s) EC2 em "
            f"execução em {REGION}. Total de instâncias: "
            f"{resultado.get('total_de_instancias', 0)}."
        )

    if ESTADO_AUDITORIA["ebs"]["verificado"]:
        resultado = ESTADO_AUDITORIA["ebs"]["resultado"]
        if resultado.get("erro"):
            return resultado["erro"]
        return (
            f"Existem {resultado.get('total_de_volumes', 0)} volume(s) EBS. "
            f"Não associados: {resultado.get('volumes_nao_associados', 0)}."
        )

    if ESTADO_AUDITORIA["elastic_ips"]["verificado"]:
        resultado = ESTADO_AUDITORIA["elastic_ips"]["resultado"]
        if resultado.get("erro"):
            return resultado["erro"]
        return (
            f"Existem {resultado.get('total_de_enderecos', 0)} endereço(s) "
            f"Elastic IP(s). Não associados: "
            f"{resultado.get('enderecos_nao_associados', 0)}."
        )

    if ESTADO_AUDITORIA["nat_gateways"]["verificado"]:
        resultado = ESTADO_AUDITORIA["nat_gateways"]["resultado"]
        if resultado.get("erro"):
            return resultado["erro"]
        return (
            f"Existem {resultado.get('total_encontrado', 0)} NAT Gateway(s) "
            f"em {REGION}."
        )

    return "Nenhuma ferramenta foi executada para responder à consulta."


def mostrar_capacidades() -> None:
    print(
        "\nPosso:\n"
        "- executar uma auditoria completa de EC2, EBS, Elastic IPs e "
        "NAT Gateway;\n"
        "- responder perguntas específicas sobre esses recursos;\n"
        "- identificar instâncias interrompidas, volumes EBS não associados "
        "e Elastic IPs não associados;\n"
        "- validar se todas as etapas da auditoria foram concluídas.\n\n"
        "O agente opera somente em modo de leitura e não responde "
        "perguntas fora desse escopo."
    )


def eh_pedido_de_ajuda(texto: str) -> bool:
    normalizado = texto.lower().strip().rstrip("?")
    return normalizado in {
        "ajuda",
        "help",
        "o que você pode fazer",
        "o que voce pode fazer",
        "quais são suas capacidades",
        "quais sao suas capacidades",
    }



def eh_consulta_aws_suportada(texto: str) -> bool:
    """Filtra consultas por termos do laboratório e comandos gerais explícitos.

    Este filtro por palavras-chave não realiza classificação semântica.
    A simples presença de AWS ou auditoria não torna uma pergunta suportada.
    """
    normalizado = " ".join(texto.lower().split()).rstrip(".!?")

    pedidos_gerais = {
        "auditoria",
        "auditoria completa",
        "auditoria aws",
        "auditoria completa aws",
        "auditoria da aws",
        "auditoria completa da aws",
        "auditoria na aws",
        "auditoria completa na aws",
        "audite a aws",
        "auditar aws",
        "faça uma auditoria completa",
        "faca uma auditoria completa",
        "execute uma auditoria completa",
        "análise completa",
        "analise completa",
    }
    if normalizado in pedidos_gerais:
        return True

    padroes = (
        r"\b(?:ec2|ebs|elastic ips?|nat gateways?)\b",
        r"\b(?:instâncias?|instancias?|volumes?)\b",
        r"\b(?:endereços?|enderecos?) ipv4\b",
        r"\b(?:ip público|ip publico|ips públicos|ips publicos)\b",
        r"\brecursos? (?:da |na )?aws\b",
    )
    return any(re.search(padrao, normalizado) for padrao in padroes)


def eh_auditoria_completa(texto: str) -> bool:
    normalizado = texto.lower()
    return any(
        termo in normalizado
        for termo in (
            "auditoria",
            "audite",
            "auditar",
            "análise completa",
            "analise completa",
        )
    )

def validar_entrada(texto: str) -> bool:
    return bool(texto.strip()) and len(texto) <= 2000


def obter_pendencias() -> list[str]:
    nomes = {
        "ec2": "instâncias EC2",
        "ebs": "volumes EBS",
        "elastic_ips": "Elastic IPs",
        "nat_gateways": "NAT Gateways",
    }

    return [
        nomes[chave]
        for chave in nomes
        if not ESTADO_AUDITORIA[chave]["verificado"]
    ]


def executar_auditoria(objetivo: str) -> None:
    reiniciar_estado()
    agente = criar_agente(modo="auditoria")

    solicitacao = (
        f"Objetivo delegado pelo usuário:\n{objetivo}\n\n"
        "Execute a auditoria completa e siga o procedimento obrigatório."
    )

    try:
        resultado = agente(
            solicitacao,
            limits={
                "turns": MAX_TURNS,
                "output_tokens": MAX_OUTPUT_TOKENS,
                "total_tokens": MAX_TOTAL_TOKENS,
            },
        )

        resposta_final = extrair_texto_resultado(resultado)

        if not ESTADO_AUDITORIA["conclusao_validada"]:
            print("\nAuditoria incompleta.")

            pendencias = obter_pendencias()
            falhas = obter_falhas()

            if pendencias:
                print(
                    "Verificações pendentes: "
                    + ", ".join(pendencias)
                    + "."
                )

            if falhas:
                print("\nNão foi possível verificar:")
                for categoria, mensagem in falhas.items():
                    print(f"- {categoria}: {mensagem}")

            if not pendencias and not falhas:
                print("O agente não executou a validação final.")

            return

        if not resposta_final:
            resposta_final = gerar_relatorio_deterministico()

        print(f"\nAgente:\n{resposta_final}")

    except MaxTokensReachedException:
        if ESTADO_AUDITORIA["conclusao_validada"]:
            resposta_final = gerar_relatorio_deterministico()
            print(f"\nAgente:\n{resposta_final}")
            return

        logger.exception(
            "O modelo atingiu o limite de saída antes da conclusão"
        )
        print(
            "\nAuditoria interrompida porque o modelo atingiu "
            "o limite de tokens antes da conclusão."
        )

    except (BotoCoreError, ClientError) as erro:
        print(f"\nErro da AWS: {erro_aws('Amazon Bedrock', erro)}")

    except Exception as erro:
        logger.exception("Erro inesperado durante a execução")
        print(
            "\nErro inesperado: "
            f"{type(erro).__name__}. {erro}"
        )


def executar_consulta(pergunta: str) -> None:
    reiniciar_estado()
    agente = criar_agente(modo="consulta")

    try:
        resultado = agente(
            pergunta,
            limits={
                "turns": 4,
                "output_tokens": 700,
                "total_tokens": 6000,
            },
        )

        resposta_final = extrair_texto_resultado(resultado)

        if not resposta_final:
            resposta_final = gerar_resposta_consulta()

        print(f"\nAgente:\n{resposta_final}")

    except (BotoCoreError, ClientError) as erro:
        print(f"\nErro da AWS: {erro_aws('Amazon Bedrock', erro)}")
    except Exception as erro:
        logger.exception("Erro inesperado durante a consulta")
        print(
            "\nErro inesperado: "
            f"{type(erro).__name__}. {erro}"
        )



def mostrar_cabecalho() -> None:
    os.system("cls" if os.name == "nt" else "clear")
    print("=" * 72)
    print("Agente autônomo de auditoria AWS")
    print("Strands Agents com Amazon Nova Micro")
    print(f"Região: {REGION}")
    print("Somente leitura. Nenhuma alteração será realizada.")
    print("=" * 72)
    print("\nPressione Enter para executar a auditoria completa.")
    print("Digite uma pergunta, 'ajuda', 'limpar' ou 'sair'.")


def main() -> None:
    mostrar_cabecalho()

    while True:
        try:
            entrada = input("\nPergunte: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nEncerrando.")
            break

        if entrada.lower() in {"sair", "exit", "quit"}:
            print("Encerrando.")
            break

        if entrada.lower() in {"clear", "cls", "limpar"}:
            mostrar_cabecalho()
            continue

        if eh_pedido_de_ajuda(entrada):
            mostrar_capacidades()
            continue

        objetivo = entrada or OBJETIVO_PADRAO

        if not validar_entrada(objetivo):
            print("\nEntrada inválida. O limite é de 2.000 caracteres.")
            continue

        if not entrada or (
            eh_consulta_aws_suportada(entrada)
            and eh_auditoria_completa(entrada)
        ):
            executar_auditoria(objetivo)
        elif eh_consulta_aws_suportada(entrada):
            executar_consulta(entrada)
        else:
            print(
                "\nAgente:\n"
                "Esta pergunta está fora do escopo deste agente de "
                "auditoria AWS."
            )

        print(
            "\nPressione Enter para uma auditoria completa. "
            "Digite uma pergunta, 'ajuda', 'limpar' ou 'sair'."
        )


if __name__ == "__main__":
    main()

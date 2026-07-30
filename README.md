# Laboratório Strands Agents para inventário e auditoria de recursos AWS

Este pacote cria um ambiente pequeno para testar o agente orientado a uma meta.

## Arquitetura

```text
Usuário
   │
   ▼
AWS CloudShell
   │
   ▼
Aplicação Python: app.py
   │
   ├── Limpa a tela do terminal
   ├── Valida a entrada
   └── Classifica a solicitação
          │
          ├── Ajuda
          │      └── Resposta local, sem chamar o Amazon Bedrock
          │
          ├── Pergunta fora do escopo
          │      └── Resposta local, sem chamar o Amazon Bedrock
          │
          ├── Consulta AWS específica
          │      └── Modo de consulta
          │
          └── Auditoria completa
                 └── Modo orientado a uma meta
                          │
                          ▼
                 Strands Agents
                 Agent Loop
                          │
                          ▼
                 Amazon Bedrock
                          │
                          ▼
                 Amazon Nova Micro
                          │
          ┌───────────────┼────────────────┐
          │               │                │
          ▼               ▼                ▼
Seleciona ferramentas   Analisa os      Decide quando
necessárias             resultados      continuar ou concluir
          │
          ▼
Ferramentas Python
   │
   ├── auditar_instancias_ec2()
   ├── auditar_volumes_ebs()
   ├── auditar_elastic_ips()
   ├── auditar_nat_gateways()
   └── validar_conclusao_da_auditoria()
          │
          ▼
APIs da AWS
   │
   └── Amazon EC2
          │
          ├── Instâncias EC2
          ├── Volumes EBS
          ├── Endereços IPv4 públicos
          └── NAT Gateways
                 │
                 ▼
          Estado da auditoria
                 │
                 ├── EC2 verificado?
                 ├── EBS verificado?
                 ├── IPv4 verificado?
                 └── NAT Gateway verificado?
                         │
                         ▼
              Validação da conclusão
                         │
               ┌─────────┴─────────┐
               │                   │
               ▼                   ▼
        Existem pendências    Meta concluída
               │                   │
               ▼                   ▼
       Agente continua       Relatório final
       usando ferramentas           │
                                    ▼
                              Exibido ao usuário
```

## Recursos criados no modo padrão

- Uma VPC `/24`.
- Uma sub-rede privada `/28`, sem atribuição automática de IPv4 público.
- Um grupo de segurança sem regras de entrada.
- Uma instância `t3.nano` com Amazon Linux 2023 minimal para `x86_64`.
- Um volume raiz EBS `gp3` de 2 GiB.
- Um volume EBS `gp3` de 1 GiB sem associação.
- Nenhum NAT Gateway.
- Nenhum endereço IPv4 público, por padrão.

A instância permanece em execução apenas durante a inicialização e solicita o
próprio desligamento após aproximadamente 90 segundos. O comportamento
configurado é `stop`, não `terminate`.

Quando a instância chega ao estado `stopped`, não há cobrança pelo uso da
computação. Entretanto, o volume raiz e os demais volumes EBS continuam
existindo e gerando cobrança de armazenamento.

## Por que esta arquitetura tem custo baixo?

A instância fica em execução somente durante a criação e se desliga sozinha.
Depois disso, a cobrança recorrente principal é o armazenamento EBS.

No modo padrão, são provisionados 3 GiB de EBS:

- 2 GiB para o volume raiz da instância interrompida;
- 1 GiB para o volume sem associação.

Considerando a referência de US$ 0,08 por GiB-mês do `gp3`, os 3 GiB
provisionados correspondem a aproximadamente US$ 0,24 se a pilha permanecer
durante um mês completo. Para um laboratório removido no mesmo dia, o valor
de armazenamento é uma pequena fração disso.

O endereço IPv4 público não associado está desativado por padrão. Caso seja
habilitado, ele gerará cobrança enquanto permanecer alocado.

O template do AWS CloudFormation não cria um NAT Gateway, pois esse recurso
possui cobrança por hora e pelo volume de dados processados. A ausência de
NAT Gateway também é um resultado válido para a ferramenta de auditoria.

O uso do Amazon Nova Micro pelo aplicativo é cobrado separadamente pelo
Amazon Bedrock.

## Passo 01: Implantação sugerida via CloudShell

No AWS CloudShell em `us-east-1`, carregue o arquivo `cloudformation.yaml` e
execute:

```bash
aws cloudformation validate-template \
  --template-body file://cloudformation.yaml \
  --region us-east-1
```

Depois:

```bash
aws cloudformation deploy \
  --template-file cloudformation.yaml \
  --stack-name strands-audit-lab \
  --region us-east-1
```

Essa etapa também pode ser realizada pelo console do AWS CloudFormation,
criando uma pilha com o arquivo `cloudformation.yaml`.

## Passo 02: Baixar e Instalar o Strands Agents no CloudShell

No AWS CloudShell, execute:

```bash
wget -O strands-agents-auditoria-aws.zip \
  https://github.com/VoceCertificado/strands-agents-auditoria-aws/archive/refs/heads/main.zip
```

Descompacte os arquivos:

```bash
unzip strands-agents-auditoria-aws.zip
```

Entre na pasta do projeto:

```bash
cd strands-agents-auditoria-aws-main
```

Instale o projeto:

```bash
chmod +x setup.sh
./setup.sh
```

O script criará um ambiente virtual. Quando a instalação terminar, execute:

```bash
source .venv/bin/activate && python app.py
```

Você verá:

```text
========================================================================
Agente autônomo de auditoria AWS
Strands Agents com Amazon Nova Micro
Região: us-east-1
Somente leitura. Nenhuma alteração será realizada.
========================================================================

Pressione Enter para executar a auditoria completa.
Digite uma pergunta, 'ajuda', 'limpar' ou 'sair'.
```

Em consultas específicas, o agente utiliza somente as ferramentas necessárias.

Na auditoria completa, o agente executa as quatro ferramentas de auditoria e,
ao final, utiliza `validar_conclusao_da_auditoria()` para confirmar que todas
as categorias obrigatórias foram verificadas:

```text
auditar_instancias_ec2()
auditar_volumes_ebs()
auditar_elastic_ips()
auditar_nat_gateways()
validar_conclusao_da_auditoria()
```

## Descobertas esperadas

No modo padrão:

- uma instância EC2 no estado `stopped`;
- um volume raiz EBS de 2 GiB associado à instância;
- um volume EBS de 1 GiB no estado `available`;
- nenhum endereço IPv4 público criado pelo laboratório;
- nenhum NAT Gateway.

Com `CreateUnusedPublicIpv4=true`:

- as descobertas anteriores;
- um endereço IPv4 público sem `AssociationId`.

## Limpeza

1) Exclua a pilha via AWS CloudFormation.
2) Exclua o ambiente do AWS CloudShell acessando o menu superior direito, `Ações -> Excluir`.
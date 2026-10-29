# Laboratório Strands Agents para inventário e auditoria de recursos AWS

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![AWS CloudShell](https://img.shields.io/badge/AWS-CloudShell-FF9900)
![Amazon Bedrock](https://img.shields.io/badge/Amazon-Bedrock-232F3E)
![Strands Agents](https://img.shields.io/badge/Strands-Agents-008080)
[![Licença MIT](https://img.shields.io/badge/Licen%C3%A7a-MIT-green)](LICENSE)

Este pacote cria um pequeno ambiente na AWS para executar um agente orientado a uma meta de auditoria.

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
          ├── Pergunta fora do escopo
          │      └── Resposta local, sem chamar o Amazon Bedrock
          ├── Consulta AWS específica
          │      └── Modo de consulta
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
          ├── Elastic IPs
          └── NAT Gateways
                 │
                 ▼
          Estado da auditoria
                 │
                 ├── EC2 verificado?
                 ├── EBS verificado?
                 ├── Elastic IPs verificados?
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

## Passo 01: Baixar o projeto no AWS CloudShell

Na página do console AWS, mude para a região `us-east-1 | EUA (Norte da Virgínia)`.

Abra o AWS CloudShell e execute:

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

Os próximos passos devem ser executados dentro dessa pasta.

## Passo 02: Visualizar e implantar o laboratório

Para visualizar o template do AWS CloudFormation, execute:

```bash
aws cloudformation validate-template \
  --template-body file://./cloudformation.yaml \
  --region us-east-1
```
Pressione a tecla `q` para fechar a visualização.

Depois, iremos implantar a pilha:

```bash
aws cloudformation deploy \
  --template-file ./cloudformation.yaml \
  --stack-name strands-audit-lab \
  --region us-east-1
```

Aguarde a conclusão do comando antes de iniciar o agente. Essa etapa também
pode ser realizada pelo console do AWS CloudFormation, criando uma pilha com
o arquivo `cloudformation.yaml`.

## Passo 03: Instalar e executar o agente

Conceda permissão de execução ao script de instalação e execute-o:

```bash
chmod +x setup.sh
./setup.sh
```

O script criará um ambiente virtual e instalará as dependências. Quando a
instalação terminar, ative o ambiente e inicie o aplicativo:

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
as categorias obrigatórias foram consultadas sem erros. Se uma consulta
falhar ou ficar pendente, a auditoria será informada como incompleta:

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

1. Exclua a pilha do AWS CloudFormation:

   ```bash
   aws cloudformation delete-stack \
     --stack-name strands-audit-lab \
     --region us-east-1
   ```

Nota: Essa etapa também pode ser realizada diretamente no console do AWS CloudFormation, selecionando a pilha e clicando em `Excluir`.

2. Aguarde a exclusão completa da pilha:

   ```bash
   aws cloudformation wait stack-delete-complete \
     --stack-name strands-audit-lab \
     --region us-east-1
   ```

3. Se não precisar mais do ambiente, exclua o AWS CloudShell acessando o menu
   superior direito e selecionando `Ações` → `Excluir`.

## Licença

Este projeto é distribuído sob a licença MIT. Consulte o arquivo
[LICENSE](LICENSE) para ler os termos completos.

Copyright (c) 2026 Você Certificado.

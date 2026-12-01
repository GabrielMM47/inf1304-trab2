#!/usr/bin/env bash
# Implanta o Sebo na Nuvem no AWS Academy Learner Lab (us-east-1).
# Uso: ./deploy.sh   (variáveis opcionais: STACK, PRAZO_RESERVA_MINUTOS, SITE, VARREDURA)
#   SITE=0       não cria o bucket público do site; o site fica em build/site/ para abrir localmente
#   VARREDURA=0  cria a regra de expiração desligada (religar com scripts/retomar.sh)
set -euo pipefail

REGION=us-east-1
export AWS_DEFAULT_REGION="$REGION"
STACK="${STACK:-sebo}"
PRAZO="${PRAZO_RESERVA_MINUTOS:-2}"
SITE="${SITE:-1}"
VARREDURA="${VARREDURA:-1}"

for VAR in SITE VARREDURA; do
  if [ "${!VAR}" != 0 ] && [ "${!VAR}" != 1 ]; then
    echo "ERRO: $VAR deve ser 0 ou 1 (recebido: '${!VAR}')." >&2
    exit 1
  fi
done
if [ "$SITE" = 1 ]; then CRIAR_SITE=true; else CRIAR_SITE=false; fi
if [ "$VARREDURA" = 1 ]; then VARREDURA_ATIVA=true; else VARREDURA_ATIVA=false; fi
echo "==> site público: $([ "$SITE" = 1 ] && echo SIM || echo NÃO) | varredura de expiração: $([ "$VARREDURA" = 1 ] && echo LIGADA || echo DESLIGADA)"

cd "$(dirname "$0")"

if ! CONTA=$(aws sts get-caller-identity --query Account --output text); then
  echo "ERRO: credenciais AWS inválidas ou expiradas. Copie as credenciais do lab (AWS Details) para ~/.aws/credentials." >&2
  exit 1
fi
ARTEFATOS="sebo-artefatos-${CONTA}"

if ! aws s3api head-bucket --bucket "$ARTEFATOS" >/dev/null 2>&1; then
  echo "Criando bucket de artefatos $ARTEFATOS..."
  aws s3api create-bucket --bucket "$ARTEFATOS" >/dev/null
fi

echo "Empacotando as Lambdas..."
mkdir -p build
HASH=$(python3 scripts/empacotar.py build/pacote.zip)
CHAVE="pacote-${HASH}.zip"
if ! aws s3api head-object --bucket "$ARTEFATOS" --key "$CHAVE" >/dev/null 2>&1; then
  aws s3 cp build/pacote.zip "s3://${ARTEFATOS}/${CHAVE}"
fi

ESTADO=$(aws cloudformation describe-stacks --stack-name "$STACK" \
  --query "Stacks[0].StackStatus" --output text 2>/dev/null || true)
if [ "$ESTADO" = "ROLLBACK_COMPLETE" ] || [ "$ESTADO" = "ROLLBACK_FAILED" ]; then
  echo "AVISO: a stack $STACK está em $ESTADO porque a primeira implantação falhou." >&2
  echo "Uma stack nesse estado não pode ser atualizada; apagando-a antes de implantar de novo..." >&2
  aws cloudformation delete-stack --stack-name "$STACK"
  aws cloudformation wait stack-delete-complete --stack-name "$STACK"
fi

echo "Implantando a stack $STACK..."
aws cloudformation deploy \
  --stack-name "$STACK" \
  --template-file infra/template.yaml \
  --s3-bucket "$ARTEFATOS" \
  --s3-prefix templates \
  --parameter-overrides \
    "PrazoReservaMinutos=${PRAZO}" \
    "PacoteS3Bucket=${ARTEFATOS}" \
    "PacoteS3Key=${CHAVE}" \
    "CriarSite=${CRIAR_SITE}" \
    "VarreduraAtiva=${VARREDURA_ATIVA}" \
  --no-fail-on-empty-changeset

saida() {
  aws cloudformation describe-stacks --stack-name "$STACK" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}
API_URL=$(saida ApiUrl)
TOPICO_ARN=$(saida TopicoArn)

printf 'window.SEBO_API = "%s";\n' "$API_URL" > build/config.js

if [ "$SITE" = 0 ]; then
  # Sem bucket público: copia o site para build/site/ com o config.js apontando para a API.
  rm -rf build/site
  mkdir -p build/site
  cp -R web/. build/site/
  cp build/config.js build/site/config.js
  # Abrir o HTML direto do disco (file://) não funciona: o navegador manda "Origin: null",
  # que o CORS do API Gateway não aceita. Por isso o site é servido por localhost.
  SITE_URL="(sem site público) rode: python3 -m http.server 8000 -d build/site
            e abra http://localhost:8000/comprador.html"
elif [ -d web ]; then
  SITE_URL=$(saida SiteUrl)
  SITE_BUCKET=$(saida SiteBucket)
  echo "Publicando o site em s3://${SITE_BUCKET}/..."
  aws s3 sync web/ "s3://${SITE_BUCKET}/" --delete --exclude config.js
  aws s3 cp build/config.js "s3://${SITE_BUCKET}/config.js" --content-type application/javascript
else
  SITE_URL=$(saida SiteUrl)
  echo "AVISO: diretório web/ não encontrado; site não publicado (build/config.js foi gerado mesmo assim)." >&2
fi

echo
echo "Site:       ${SITE_URL}"
echo "API:        ${API_URL}"
echo "Tópico SNS: ${TOPICO_ARN}"

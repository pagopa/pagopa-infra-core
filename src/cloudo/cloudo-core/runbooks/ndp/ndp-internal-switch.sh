#!/usr/bin/env bash

INPUT="${1:-input.json}"
OUTPUT="${2:-output.json}"

if [[ -n "${AZURE_CLIENT_ID:-}" ]]; then
  az login --identity --client-id "$AZURE_CLIENT_ID" > /dev/null
else
  az login --identity > /dev/null
fi

# UPDATING DECOUPLER TTL VALUES

namedvalues_file="namedvalues_$INPUT"

wget "https://raw.githubusercontent.com/pagopa/pagopa-infra-core/refs/heads/main/src/cloudo/cloudo-core/runbooks/ndp/internal_nodo/$CLOUDO_ENVIRONMENT/$namedvalues_file" -O "$namedvalues_file"
wget_status=$?
if [ $wget_status -ne 0 ]; then
  echo "wget failed with exit code $wget_status while downloading $namedvalues_file" >&2
  exit $wget_status
fi

if ! jq -e 'type == "object"' "$namedvalues_file" > /dev/null 2>&1; then
  echo "downloaded file $namedvalues_file must contain a valid JSON object" >&2
  exit 1
fi

while IFS= read -r namedvalue; do

  namedvalue_name=$(jq -r '.key' <<< "$namedvalue")
  namedvalue_value=$(jq -r '.value | tostring' <<< "$namedvalue")
  body=$(jq -n \
    --arg displayName "$namedvalue_name" \
    --arg value "$namedvalue_value" \
    '{properties: {displayName: $displayName, value: $value, secret: false}}')

  response=$(az rest \
    --method PATCH \
    --uri "https://management.azure.com/subscriptions/$AZURE_SUBSCRIPTION_ID/resourceGroups/pagopa-$CLOUDO_ENVIRONMENT_SHORT-api-rg/providers/Microsoft.ApiManagement/service/pagopa-$CLOUDO_ENVIRONMENT_SHORT-apim/namedValues/$namedvalue_name?api-version=2024-05-01" \
    --headers "If-Match=*" \
    --body "$body" --verbose 2>&1)
  status=$?
  echo "$response"

  if [ "$status" -ne 0 ]; then
    echo "failed to patch APIM named value $namedvalue_name (exit code $status)" >&2
    exit "$status"
  fi

done < <(jq -c 'to_entries[]' "$namedvalues_file")

# UPDATING DECOUPLER CONFIGURATION

wget https://raw.githubusercontent.com/pagopa/pagopa-infra-core/refs/heads/main/src/cloudo/cloudo-core/runbooks/ndp/internal_nodo/$CLOUDO_ENVIRONMENT/$INPUT -O "$INPUT"
wget_status=$?
if [ $wget_status -ne 0 ]; then
  echo "wget failed with exit code $wget_status while downloading $INPUT" >&2
  exit $wget_status
fi

if ! compact=$(jq -c . "$INPUT" 2>&1); then
  echo "downloaded file $INPUT is not valid JSON: $compact" >&2
  exit 1
fi

escaped=$(printf '%s' "$compact" |
  sed 's/\\/\\\\/g; s/"/\\"/g; s#://#:\\\\/\\\\/#g')

value="<fragment><set-variable name=\"configuration\" value=\"@{return \"$escaped\";}\" /></fragment>"

jq -n --arg value "$value" \
  '{properties: {format: "rawxml", value: $value}}' \
  > "$OUTPUT"

response=$(az rest --method put \
  --url "https://management.azure.com/subscriptions/$AZURE_SUBSCRIPTION_ID/resourceGroups/pagopa-$CLOUDO_ENVIRONMENT_SHORT-api-rg/providers/Microsoft.ApiManagement/service/pagopa-$CLOUDO_ENVIRONMENT_SHORT-apim/policyFragments/decoupler-configuration?api-version=2022-08-01" \
  --headers "If-Match=*" \
  --body @"$OUTPUT" --verbose 2>&1)
status=$?
echo "$response"

slack_webhook=$(az keyvault secret show  --name ndp-activation-slack-webhook --vault-name pagopa-$CLOUDO_ENVIRONMENT_SHORT-itn-cloudo-kv | jq -r .value)
if [ "$status" -eq 0 ]; then
  message="Cambio configurazione decoupler in ambiente *$CLOUDO_ENVIRONMENT* con file https://github.com/pagopa/pagopa-infra-core/blob/main/src/cloudo/cloudo-core/runbooks/ndp/internal_nodo/$CLOUDO_ENVIRONMENT/$INPUT"
else
  message="Errore durante il cambio configurazione decoupler in ambiente $CLOUDO_ENVIRONMENT con file $INPUT (exit code $status)"
fi
curl -X POST -H 'Content-type: application/json' --data "{\"blocks\": [
      {
        \"type\": \"section\",
        \"text\": {
          \"type\": \"mrkdwn\",
          \"text\": \"$message\"
        }
      }]}" "$slack_webhook"

exit $status

import os

from azure.identity import DefaultAzureCredential
from azure.mgmt.apimanagement import ApiManagementClient
from azure.mgmt.apimanagement.models import NamedValueCreateContract
import json

SUBSCRIPTIONS = {
  "d" : "bbe47ad4-08b3-4925-94c5-1278e5819b86",
  "u" : "26abc801-0d8f-4a6e-ac5f-8e81bcc09112",
  "p" : "b9fc9419-6097-45fe-9f74-ba0641c91912"
}

SUBSCRIPTION_ID = SUBSCRIPTIONS.get(os.environ.get('CLOUDO_ENVIRONMENT_SHORT'))

APIM_RG_NAME = f"pagopa-{os.environ.get('CLOUDO_ENVIRONMENT_SHORT')}-api-rg"
APIM_NAME = f"pagopa-{os.environ.get('CLOUDO_ENVIRONMENT_SHORT')}-apim"

def build_apim_client():
  try:
    credential = DefaultAzureCredential()
    client = ApiManagementClient(credential, SUBSCRIPTION_ID)
    return client
  except Exception as e:
    print(f"Error during login: {str(e)}")
    exit(1)
    
def get_apim_named_values(client, names):
  return [
    {nv.display_name: nv.value}
    for name in names
    for nv in [client.named_value.get(
      resource_group_name=APIM_RG_NAME,
      service_name=APIM_NAME,
      named_value_id=name
    )]
  ]

def update_apim_named_values(client, values: dict):
  try:
    for name, value in values.items():
      update = NamedValueCreateContract(
        display_name=name,
        value=value,
        secret=False
      )
      print(f"Updating named value [{name}] with value [{value}]")
      client.named_value.begin_create_or_update(
        resource_group_name=APIM_RG_NAME,
        service_name=APIM_NAME,
        named_value_id=name,
        parameters=update
      )
      print(f"Successfully updated named value [{name}]")
  except Exception as e:
    print(f"Error during named value [{name}] update: {str(e)}")
    exit(1)

def main():
  import argparse

  parser = argparse.ArgumentParser(
    description="Create or update named values in Azure API Management"
  )
  
  input_source = parser.add_mutually_exclusive_group(required=True)
  input_source.add_argument("--named-value", "-v", action="append", metavar="NAME=VALUE", help="Named value to create or update; may be supplied more than once")
  input_source.add_argument("--input-file", "-f", help="JSON file containing a mapping of named value names to values")
  args = parser.parse_args()

  if args.named_value:
    values = {}
    for pair in args.named_value:
      if "=" not in pair:
        parser.error(f"Invalid named value format [{pair!r}], expected NAME=VALUE")
      name, value = pair.split("=", 1) 
      if not name.strip():
        parser.error("Named value name cannot be empty")
      if name in values:
        parser.error(f"Named value with name [{name!r}] was provided more than once")
      values[name] = value
  else:
    try:
      with open(args.input_file, encoding="utf-8") as input_file:
        input_values = json.load(input_file)
    except (OSError, json.JSONDecodeError) as error:
      parser.error(f"Cannot read named values from file [{args.input_file!r}]: {error}")
    if not isinstance(input_values, dict) or not input_values:
      parser.error("The JSON file must contain a non-empty object of named values")
    values = {}
    for name, value in input_values.items():
      if not isinstance(name, str) or not name.strip():
        parser.error("Named value names in the JSON file must be non-empty strings")
      if value is None or isinstance(value, (dict, list)):
        parser.error(f"Value for named value with name [{name!r}] must be a scalar")
      values[name] = value if isinstance(value, str) else json.dumps(value)

  apim_client = build_apim_client()
  
  current_values = get_apim_named_values(apim_client, values.keys())
  print(f"Current values: {current_values}")
  
  print(f"Updating to: {values}")
  update_apim_named_values(apim_client, values)
  print()

if __name__ == "__main__":
  main()

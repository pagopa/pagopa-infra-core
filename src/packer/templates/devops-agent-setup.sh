#!/usr/bin/env bash
set -euo pipefail

echo "CUSTOM!!!"

function check_command(){
  if command -v "$1";
  then
    echo "✅ $1 installed"
  else
    echo "❌ $1 NOT installed"
    exit 1
  fi
}

### GraalVM (JDK + native-image, for Java native compilation)
GRAALVM_VERSION="${GRAALVM_VERSION:-21.0.2}"
wget "https://github.com/graalvm/graalvm-ce-builds/releases/download/jdk-${GRAALVM_VERSION}/graalvm-community-jdk-${GRAALVM_VERSION}_linux-x64_bin.tar.gz" && \
tar -zxvf "graalvm-community-jdk-${GRAALVM_VERSION}_linux-x64_bin.tar.gz" -C /opt && \
ln -s "$(find /opt -maxdepth 1 -type d -name "graalvm-community-openjdk-${GRAALVM_VERSION}*")" /opt/graalvm

echo "JAVA_HOME=/opt/graalvm" >> /etc/environment
echo "JAVA_HOME_21_X64=/opt/graalvm" >> /etc/environment
echo 'PATH="/opt/graalvm/bin:'"$PATH"'"' >> /etc/environment
export JAVA_HOME=/opt/graalvm
export JAVA_HOME_21_X64=/opt/graalvm
export PATH="/opt/graalvm/bin:$PATH"

if [ -d "/agent" ]; then
    echo "JAVA_HOME=/opt/graalvm" >> /agent/.env
    echo "JAVA_HOME_21_X64=/opt/graalvm" >> /agent/.env
fi

check_command "java"
check_command "native-image"

# native-image needs a C toolchain + zlib headers to link the native binary
apt-get -y update
apt-get -y install build-essential zlib1g-dev

### HELM
az acr helm install-cli -y --client-version 3.16.3

check_command "helm"

### DOCKER & DOCKER COMPOSE
# setup DOCKER installation from https://docs.docker.com/engine/install/ubuntu/
curl -fsSL https://download.docker.com/linux/ubuntu/gpg |
    gpg --dearmor -o /usr/share/keyrings/docker-archive-keyring.gpg

echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/docker-archive-keyring.gpg] https://download.docker.com/linux/ubuntu \
  $(lsb_release -cs) stable" | tee /etc/apt/sources.list.d/docker.list > /dev/null

apt-get -y update
apt-get -y --allow-unauthenticated install docker-ce docker-ce-cli containerd.io docker-compose-plugin

check_command "docker"

### YQ from https://github.com/mikefarah/yq#install
YQ_VERSION="${YQ_VERSION:-v4.45.1}"
YQ_BINARY="yq_linux_amd64"
wget "https://github.com/mikefarah/yq/releases/download/${YQ_VERSION}/${YQ_BINARY}.tar.gz" -O - |\
  tar xz && mv ${YQ_BINARY} /usr/bin/yq

check_command "yq"

### SOPS from https://github.com/mozilla/sops
SOPS_VERSION="${SOPS_VERSION:-3.9.4}"
wget "https://github.com/mozilla/sops/releases/download/v${SOPS_VERSION}/sops_${SOPS_VERSION}_amd64.deb"
apt install -y "$PWD/sops_${SOPS_VERSION}_amd64.deb"

check_command "sops"

### Velero
VELERO_VERSION="${VELERO_VERSION:-v1.13.2}"
wget "https://github.com/vmware-tanzu/velero/releases/download/${VELERO_VERSION}/velero-${VELERO_VERSION}-linux-amd64.tar.gz" && \
tar -zxvf "velero-${VELERO_VERSION}-linux-amd64.tar.gz" && \
sudo mv "velero-${VELERO_VERSION}-linux-amd64/velero" /usr/bin/velero

check_command "velero"

### Packer
curl -fsSL https://apt.releases.hashicorp.com/gpg | sudo gpg --dearmor -o /usr/share/keyrings/hashicorp-archive-keyring.gpg && \
echo "deb [signed-by=/usr/share/keyrings/hashicorp-archive-keyring.gpg] https://apt.releases.hashicorp.com $(lsb_release -cs) main" | sudo tee /etc/apt/sources.list.d/hashicorp.list > /dev/null && \
sudo apt-get update && \
sudo apt-get install -y packer

check_command "packer"

### Maven
MAVEN_VERSION="${MAVEN_VERSION:-3.9.9}"
wget "https://archive.apache.org/dist/maven/maven-3/${MAVEN_VERSION}/binaries/apache-maven-${MAVEN_VERSION}-bin.tar.gz" && \
tar -zxvf "apache-maven-${MAVEN_VERSION}-bin.tar.gz" -C /opt && \
ln -s "/opt/apache-maven-${MAVEN_VERSION}/bin/mvn" /usr/bin/mvn

check_command "mvn"

### TEMPORAL
TEMPORAL_VERSION="${TEMPORAL_VERSION:-1.1.2}"
wget "https://github.com/temporalio/cli/releases/download/v${TEMPORAL_VERSION}/temporal_cli_${TEMPORAL_VERSION}_linux_amd64.tar.gz" && \
tar -zxvf "temporal_cli_${TEMPORAL_VERSION}_linux_amd64.tar.gz" && \
sudo mv temporal /usr/bin/temporal

check_command "temporal"

### ARGOCD
ARGOCD_VERSION="${ARGOCD_VERSION:-2.13.5}"
wget "https://github.com/argoproj/argo-cd/releases/download/v${ARGOCD_VERSION}/argocd-linux-amd64" && \
chmod +x argocd-linux-amd64 && \
sudo mv argocd-linux-amd64 /usr/bin/argocd

check_command "argocd"

### NodeJS 20.x
if [ -f /usr/share/keyrings/nodesource.gpg ]; then
    echo "Removing existing NodeSource GPG key..."
    rm -f /usr/share/keyrings/nodesource.gpg
fi

if [ -f /etc/apt/sources.list.d/nodesource.list ]; then
    echo "Removing existing NodeSource repository configuration..."
    rm -f /etc/apt/sources.list.d/nodesource.list
fi

curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key | \
    gpg --dearmor -o /usr/share/keyrings/nodesource.gpg

echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/nodesource.gpg] https://deb.nodesource.com/node_20.x nodistro main" | \
    tee /etc/apt/sources.list.d/nodesource.list > /dev/null

apt-get update
apt-get install -y nodejs

check_command "node"
check_command "npm"

echo "Node.js version: $(node --version)"
echo "npm version: $(npm --version)"

### YARN
npm install -g yarn

check_command "yarn"

echo "Yarn version: $(yarn --version)"

# Make "yarn global add" install binaries into /usr/local/bin, already on PATH for every
# user/session, instead of yarn's default per-user global folder which isn't
yarn config set prefix /usr/local

### Python venv
# Terraform local-exec scripts (e.g. keyvault_client_certificates) create their own
# virtualenv with `python3 -m venv`: on Ubuntu 24.04 pip cannot install system-wide (PEP 668)
apt-get install -y python3-venv

if python3 -m venv /tmp/venv-check && /tmp/venv-check/bin/pip --version; then
  echo "✅ python3-venv installed"
  rm -rf /tmp/venv-check
else
  echo "❌ python3-venv NOT working"
  exit 1
fi

### prepare machine for k6 large load test
cat <<'EOF' > /etc/sysctl.d/99-agent.conf
net.ipv4.ip_local_port_range = 1024 65535
net.ipv4.tcp_tw_reuse = 1
net.ipv4.tcp_timestamps = 1
EOF
sysctl -p /etc/sysctl.d/99-agent.conf

cat <<'EOF' > /etc/security/limits.d/99-agent.conf
*    soft nofile 250000
*    hard nofile 250000
EOF

# Configure a shared system-wide directory for Azure CLI extensions so all users,
# including the AzDevOps agent service, can discover and run installed plugins.
mkdir -p /opt/az/cliextensions
export AZURE_EXTENSION_DIR=/opt/az/cliextensions
echo 'AZURE_EXTENSION_DIR=/opt/az/cliextensions' >> /etc/environment

# Inject the environment variable into the AzDevOps agent configuration
if [ -d "/agent" ]; then
    echo "AZURE_EXTENSION_DIR=/opt/az/cliextensions" >> /agent/.env
fi

az extension add --name rdbms-connect --upgrade --yes
chmod -R 755 /opt/az/cliextensions

# Verify installation output in Packer build logs
az extension show --name rdbms-connect --query "{Name:name, Version:version}" --output table

### Cleanup build artifacts to keep the resulting image/VM small
rm -f "sops_${SOPS_VERSION}_amd64.deb" \
      "velero-${VELERO_VERSION}-linux-amd64.tar.gz" \
      "temporal_cli_${TEMPORAL_VERSION}_linux_amd64.tar.gz" \
      "apache-maven-${MAVEN_VERSION}-bin.tar.gz" \
      "graalvm-community-jdk-${GRAALVM_VERSION}_linux-x64_bin.tar.gz"
rm -rf "velero-${VELERO_VERSION}-linux-amd64" \
       "temporal_cli_${TEMPORAL_VERSION}_linux_amd64"

apt-get clean
rm -rf /var/lib/apt/lists/*

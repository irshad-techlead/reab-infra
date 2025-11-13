# 🧭 EKS Cluster Access & Management Guide

This guide explains how to connect to the **AWS EKS cluster**, configure credentials, and manage Kubernetes resources using **kubectl** and **K9s**.

---

## 📋 Prerequisites

Before connecting to the EKS cluster, make sure you have the following tools installed:

| Tool | Purpose | Installation |
|------|----------|---------------|
| **AWS CLI v2+** | Interact with AWS and update kubeconfig | [Install AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) |
| **kubectl** | Kubernetes command-line tool | [Install kubectl](https://kubernetes.io/docs/tasks/tools/) |
| **K9s** | Terminal UI for managing Kubernetes clusters | [Install K9s](https://k9scli.io/topics/install/) |

---

## 🔐 Step 1: Configure AWS Credentials

You’ll need valid **AWS Access Key ID** and **AWS Secret Access Key** credentials to authenticate.

### Option 1 — Configure AWS CLI (recommended)

```bash
aws configure
```

You’ll be prompted for:

```
AWS Access Key ID [None]: <your_aws_access_key_id>
AWS Secret Access Key [None]: <your_aws_secret_access_key>
Default region name [None]: <your_aws_region>
Default output format [None]: json
```

### Option 2 — Set as Environment Variables

This is useful for CI/CD pipelines or temporary sessions:

```bash
export AWS_ACCESS_KEY_ID="<your_aws_access_key_id>"
export AWS_SECRET_ACCESS_KEY="<your_aws_secret_access_key>"
export AWS_DEFAULT_REGION="<your_region>"
```

Verify credentials:

```bash
aws sts get-caller-identity
```

Expected output (example):
```json
{
    "UserId": "AID***********",
    "Account": "123456789012",
    "Arn": "arn:aws:iam::123456789012:user/your-user"
}
```

---

## ☁️ Step 2: Connect to the EKS Cluster

Once your AWS credentials are configured, update your kubeconfig to include the EKS cluster context:

```bash
aws eks update-kubeconfig --region <your-region> --name <your-cluster-name>
```

Example:
```bash
aws eks update-kubeconfig --region eu-central-1 --name konan-dev-cluster
```

This will:
- Retrieve the cluster’s endpoint and authentication details.
- Merge them into your `~/.kube/config` file.

Check connection:

```bash
kubectl get nodes
```

If successful, you’ll see a list of cluster nodes.

---

## 🧑‍💻 Step 3: Install and Use K9s

K9s provides an interactive terminal UI for managing Kubernetes resources efficiently.

### 🔧 Installation

**macOS (Homebrew):**
```bash
brew install derailed/k9s/k9s
```

**Linux:**
```bash
curl -sS https://webinstall.dev/k9s | bash
```

**Windows (Chocolatey):**
```powershell
choco install k9s
```

### 🚀 Launch K9s

```bash
k9s
```

K9s will automatically detect your current Kubernetes context and namespace.

---

## 🧭 Common K9s Shortcuts

| Key | Description |
|-----|--------------|
| `:` | Command mode (type `:pods`, `:deployments`, etc.) |
| `/` | Search/filter |
| `d` | Describe selected resource |
| `l` | Show logs for selected pod |
| `s` | Shell into the selected pod |
| `ctrl + a` | Switch Kubernetes context |
| `ctrl + n` | Switch namespace |
| `?` | Show all shortcuts/help |

📘 **Official K9s Help:**  
[https://k9scli.io/topics/commands/](https://k9scli.io/topics/commands/)

---

## 🧩 Step 4: Managing Contexts and Namespaces

List available contexts:
```bash
kubectl config get-contexts
```

Switch context:
```bash
kubectl config use-context <context-name>
```

List namespaces:
```bash
kubectl get ns
```

Set a default namespace:
```bash
kubectl config set-context --current --namespace=<namespace>
```

---

## 🔒 Step 5: (Optional) Using AWS SSO or IAM Roles

If your organization uses AWS SSO or IAM role-based authentication:

```bash
aws sso login --profile <your-sso-profile>
```

Then connect:
```bash
aws eks update-kubeconfig --region <your-region> --name <your-cluster-name> --profile <your-sso-profile>
```

---

## ✅ Verification Checklist

- [ ] AWS CLI installed and configured  
- [ ] kubectl installed  
- [ ] K9s installed  
- [ ] Able to list cluster nodes (`kubectl get nodes`)  
- [ ] Able to launch K9s and view resources  

---

## 🧾 Quick Summary

```bash
# 1. Export credentials
export AWS_ACCESS_KEY_ID="AKIA********"
export AWS_SECRET_ACCESS_KEY="**************"
export AWS_DEFAULT_REGION="me-central-1"

# 2. Update kubeconfig
aws eks update-kubeconfig --region me-central-1 --name reab

# 3. Verify access
kubectl get pods -A

# 4. Open K9s
k9s
```

---

## 🪪 Notes

- Make sure your AWS user or role has `eks:DescribeCluster` and `eks:ListClusters` permissions.
- Avoid committing your AWS credentials to version control.
- Rotate your AWS keys regularly.
---

# Manual Scaling

## To scale a specific workload navigate to its respective HPA and change the spec.replicas.min value

### Backend location:
- staging: reab-infra/manifests/apps/staging/backend/hpa.yaml
- production: reab-infra/manifests/apps/production/backend/hpa.yaml

### Frontend location:
- reab-infra/manifests/apps/staging/frontend/hpa.yaml
- reab-infra/manifests/apps/production/frontend/hpa.yaml

### Recommendation Engine location:
- reab-infra/manifests/apps/staging/recommendation-ai/hpa.yaml
- reab-infra/manifests/apps/production/recommendation-ai/hpa.yaml 

#### Note: Make sure to commit to the main branch and wait for 5 minutes for the changes to be applied

---

# Reading Logs

### Use the loki dashboard in grafana

- Navigate to https://monitoring.reab.com
- Login with your credentials
- Navigate to Loki Dashboard
- Choose the namespace (staging, production)
- Choose the workload you want to see the logs for (backend, frontend, recommendation-ai)
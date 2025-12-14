AWS_REGION=us-east-1                 # change if needed
AWS_ACCOUNT=808379768051


aws ecr get-login-password --region $AWS_REGION \
  |  docker login --username AWS --password-stdin "$AWS_ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com"

docker build -t om-packaging:latest .

docker tag om-packaging:latest "$AWS_ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com/om-packaging:latest"
docker push "$AWS_ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com/om-packaging:latest"
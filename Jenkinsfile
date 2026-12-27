pipeline {
    agent any

    environment {
        AWS_REGION = 'eu-north-1'
        ACCOUNT_ID = '782083515053'
        ECR_REPO   = '782083515053.dkr.ecr.eu-north-1.amazonaws.com/devops-project'
        IMAGE_TAG  = "${BUILD_NUMBER}"
    }

    stages {
        stage('Checkout') {
            steps {
                checkout scm
            }
        }

        stage('Build Docker Image') {
            steps {
                sh 'docker build -t devops-project:${IMAGE_TAG} .'
                sh 'docker tag devops-project:${IMAGE_TAG} ${ECR_REPO}:${IMAGE_TAG}'
                sh 'docker tag devops-project:${IMAGE_TAG} ${ECR_REPO}:latest'
            }
        }

        stage('Run Tests') {
            steps {
                sh '''
                    python3 -m venv venv
                    . venv/bin/activate
                    pip install -q -r requirements.txt
                    pytest tests/ -v
                '''
            }
        }

        stage('Trivy Scan') {
            steps {
                sh 'trivy image --exit-code 0 --severity HIGH,CRITICAL ${ECR_REPO}:${IMAGE_TAG}'
            }
        }

        stage('Push to ECR') {
            steps {
                sh 'aws ecr get-login-password --region ${AWS_REGION} | docker login --username AWS --password-stdin ${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com'
                sh 'docker push ${ECR_REPO}:${IMAGE_TAG}'
                sh 'docker push ${ECR_REPO}:latest'
            }
        }

        stage('Deploy to EKS') {
            steps {
                sh 'kubectl set image deployment/devops-app devops-app=${ECR_REPO}:${IMAGE_TAG} --record'
                sh 'kubectl rollout status deployment/devops-app'
            }
        }
    }

    post {
        always {
            echo 'Pipeline finished.'
        }
    }
}

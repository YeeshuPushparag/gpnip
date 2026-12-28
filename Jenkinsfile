// GPNIP pipeline: test, build the generator image, push it to ECR and deploy changed
// Databricks code (both main only).
// The work is done by the scripts in ci/, so it can be read and tried by hand.
pipeline {
    agent any

    options {
        timestamps()
        timeout(time: 30, unit: 'MINUTES')
        disableConcurrentBuilds()
        buildDiscarder(logRotator(numToKeepStr: '20'))
    }

    environment {
        AWS_DEFAULT_REGION = 'ap-south-1'
        ECR_REPOSITORY     = 'gpnip-generator'
    }

    stages {
        stage('Test') {
            steps {
                sh 'bash ci/run-tests.sh'
            }
        }

        stage('Build image') {
            steps {
                sh 'bash ci/image.sh build'
            }
        }

        stage('Push image') {
            when { branch 'main' }
            steps {
                sh 'bash ci/image.sh push'
            }
        }

        // Only when something in databricks/ changed. The job gpnip-databricks deploys by hand.
        stage('Deploy to Databricks') {
            when {
                allOf {
                    branch 'main'
                    changeset 'databricks/**'
                }
            }
            environment {
                DATABRICKS_HOST  = credentials('gpnip-databricks-host')
                DATABRICKS_TOKEN = credentials('gpnip-databricks-token')
            }
            steps {
                sh 'bash ci/databricks.sh deploy'
            }
        }
    }

    post {
        always {
            // Keep the server's disk from filling with old images.
            sh 'docker image prune -af --filter "until=24h" || true'
            cleanWs()
        }
    }
}

// GPNIP pipeline: test, build the generator image, push it to ECR (main only).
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
    }

    post {
        always {
            // Keep the server's disk from filling with old images.
            sh 'docker image prune -af --filter "until=24h" || true'
            cleanWs()
        }
    }
}

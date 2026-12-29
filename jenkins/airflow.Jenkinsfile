// GPNIP Airflow job: plan, create or destroy Airflow on Amazon MWAA (terraform/airflow).
//
// Started by hand only: Build with Parameters. Do not add a webhook or schedule.
// The work is done by ci/platform.sh. Set-up and use: jenkins/README.md.
pipeline {
    agent any

    parameters {
        choice(name: 'ACTION', choices: ['plan', 'apply', 'destroy'],
               description: 'plan shows what would change and changes nothing. apply creates Airflow and its NAT gateway, or uploads changed workflows (billed until destroyed). destroy deletes all of it, with the run history. apply and destroy wait for your approval.')
    }

    options {
        timestamps()
        timeout(time: 3, unit: 'HOURS')
        disableConcurrentBuilds()
        buildDiscarder(logRotator(numToKeepStr: '30'))
    }

    environment {
        AWS_DEFAULT_REGION = 'ap-south-1'
        GPNIP_STACK        = 'terraform/airflow'
    }

    stages {
        stage('Plan') {
            steps {
                script {
                    currentBuild.description = params.ACTION
                }
                // The very first build has no parameters yet, so it plans.
                sh "bash ci/platform.sh plan ${params.ACTION ?: 'plan'}"
            }
        }

        // The plan file exists only when there is something to change.
        stage('Approve') {
            when {
                expression { params.ACTION != 'plan' && fileExists('terraform/airflow/tfplan') }
            }
            steps {
                script {
                    def summary = readFile('terraform/airflow/summary.txt').trim()
                    currentBuild.description = "${params.ACTION}: ${summary}"

                    // No answer means no change: the build is aborted.
                    timeout(time: 15, unit: 'MINUTES') {
                        input message: "${params.ACTION}? ${summary} Read the Plan stage first.",
                              ok: "Yes, ${params.ACTION}"
                    }
                }
            }
        }

        stage('Run') {
            when {
                expression { params.ACTION != 'plan' && fileExists('terraform/airflow/tfplan') }
            }
            steps {
                sh 'bash ci/platform.sh run'
            }
        }

        // Also when nothing else changed, so an apply is the way to hand over a new token.
        stage('Databricks login') {
            when {
                expression { params.ACTION == 'apply' }
            }
            environment {
                DATABRICKS_HOST  = credentials('gpnip-databricks-host')
                DATABRICKS_TOKEN = credentials('gpnip-databricks-token')
            }
            steps {
                sh 'bash ci/airflow-login.sh store'
            }
        }

        stage('Remove login') {
            when {
                expression { params.ACTION == 'destroy' }
            }
            steps {
                sh 'bash ci/airflow-login.sh remove'
            }
        }
    }

    post {
        unsuccessful {
            // Terraform writes this file only if it could not save its state to S3. It
            // is then the only record of what was created, so it must not be deleted.
            archiveArtifacts artifacts: 'terraform/airflow/errored.tfstate', allowEmptyArchive: true
        }
        cleanup {
            cleanWs()
        }
    }
}

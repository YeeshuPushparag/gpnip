// GPNIP platform job: plan, create or destroy the Kafka cluster (terraform/platform).
//
// Started by hand only: Build with Parameters. Do not add a webhook or schedule.
// The work is done by ci/platform.sh. Set-up and use: jenkins/README.md.
pipeline {
    agent any

    parameters {
        choice(name: 'ACTION', choices: ['plan', 'apply', 'public', 'destroy'],
               description: 'plan shows what would change and changes nothing. apply creates the cluster (billed until destroyed), or makes a public one private again. public lets Databricks reach an existing cluster. destroy deletes it with all its events. All but plan wait for your approval.')
    }

    options {
        timestamps()
        timeout(time: 3, unit: 'HOURS')
        disableConcurrentBuilds()
        buildDiscarder(logRotator(numToKeepStr: '30'))
    }

    environment {
        AWS_DEFAULT_REGION = 'ap-south-1'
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
                expression { params.ACTION != 'plan' && fileExists('terraform/platform/tfplan') }
            }
            steps {
                script {
                    def summary = readFile('terraform/platform/summary.txt').trim()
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
                expression { params.ACTION != 'plan' && fileExists('terraform/platform/tfplan') }
            }
            steps {
                sh 'bash ci/platform.sh run'
            }
        }
    }

    post {
        unsuccessful {
            // Terraform writes this file only if it could not save its state to S3. It
            // is then the only record of what was created, so it must not be deleted.
            archiveArtifacts artifacts: 'terraform/platform/errored.tfstate', allowEmptyArchive: true
        }
        cleanup {
            cleanWs()
        }
    }
}

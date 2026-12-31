// GPNIP Databricks job: show, take over or deploy the bundle in databricks/.
//
// Started by hand only: Build with Parameters. Do not add a webhook or schedule; the
// Jenkinsfile in the project root deploys after a push. The work is done by
// ci/databricks.sh. Set-up and use: jenkins/README.md.
pipeline {
    agent any

    parameters {
        choice(name: 'ACTION', choices: ['plan', 'bind', 'deploy', 'live-on', 'live-off', 'schedules-on', 'schedules-off', 'app-on', 'app-off'],
               description: 'plan shows what would change and changes nothing. bind is needed once: the bundle takes over the pipeline and jobs that exist already. deploy uploads the code and updates the jobs; it waits for your approval and starts nothing. live-on and live-off switch the live stream. schedules-on and schedules-off do the same for the nightly job, the monthly training and the alert. app-on gives the analyst app its rights and starts it with the deployed code; app-off stops it.')
    }

    options {
        timestamps()
        timeout(time: 1, unit: 'HOURS')
        disableConcurrentBuilds()
        buildDiscarder(logRotator(numToKeepStr: '30'))
    }

    environment {
        AWS_DEFAULT_REGION = 'ap-south-1'
        DATABRICKS_HOST    = credentials('gpnip-databricks-host')
        DATABRICKS_TOKEN   = credentials('gpnip-databricks-token')
    }

    stages {
        stage('Take over') {
            when {
                expression { params.ACTION == 'bind' }
            }
            steps {
                sh 'bash ci/databricks.sh bind'
            }
        }

        stage('Switch') {
            when {
                expression { params.ACTION in ['live-on', 'live-off', 'schedules-on', 'schedules-off', 'app-on', 'app-off'] }
            }
            steps {
                script {
                    currentBuild.description = params.ACTION
                }
                sh "bash ci/databricks.sh ${params.ACTION}"
            }
        }

        stage('Plan') {
            when {
                expression { !(params.ACTION in ['live-on', 'live-off', 'schedules-on', 'schedules-off', 'app-on', 'app-off']) }
            }
            steps {
                script {
                    // The very first build has no parameters yet, so it plans.
                    currentBuild.description = params.ACTION ?: 'plan'
                }
                sh 'bash ci/databricks.sh plan'
            }
        }

        stage('Approve') {
            when {
                expression { params.ACTION == 'deploy' }
            }
            steps {
                script {
                    def summary = readFile('databricks-summary.txt').trim()
                    currentBuild.description = "deploy: ${summary}"

                    // No answer means no change: the build is aborted.
                    timeout(time: 15, unit: 'MINUTES') {
                        input message: "Deploy? ${summary}. Read the Plan stage first.", ok: 'Yes, deploy'
                    }
                }
            }
        }

        stage('Deploy') {
            when {
                expression { params.ACTION == 'deploy' }
            }
            steps {
                sh 'bash ci/databricks.sh deploy'
            }
        }
    }

    post {
        cleanup {
            cleanWs()
        }
    }
}

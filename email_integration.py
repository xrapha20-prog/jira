from flask import Blueprint, request, jsonify
import imaplib
import email
from email.header import decode_header
import re
import requests
import base64
import json
import os
from datetime import datetime

email_integration_bp = Blueprint('email_integration', __name__)

class EmailJiraIntegrator:
    def __init__(self, jira_url, jira_username, jira_api_token, project_key):
        self.jira_url = jira_url
        self.jira_username = jira_username
        self.jira_api_token = jira_api_token
        self.project_key = project_key
        self.jira_auth = base64.b64encode(f"{jira_username}:{jira_api_token}".encode()).decode()
    
    def parse_email_content(self, email_content):
        """
        Extrai informações estruturadas do conteúdo do e-mail
        baseado na estrutura proposta
        """
        parsed_data = {
            'summary': '',
            'description': '',
            'priority': 'Medium',
            'issue_type': 'Task',
            'reporter_name': '',
            'reporter_email': '',
            'phone': '',
            'impact': ''
        }
        
        # Extrair tipo do chamado do assunto
        subject_match = re.search(r'\[(.*?)\]\s*-\s*(.*)', email_content.get('subject', ''))
        if subject_match:
            issue_type_map = {
                'INCIDENTE': 'Bug',
                'SOLICITACAO': 'Task',
                'DUVIDA': 'Task',
                'REQUISICAO': 'Story',
                'BUG': 'Bug'
            }
            issue_type = subject_match.group(1).upper()
            parsed_data['issue_type'] = issue_type_map.get(issue_type, 'Task')
            parsed_data['summary'] = subject_match.group(2).strip()
        else:
            parsed_data['summary'] = email_content.get('subject', 'Chamado via E-mail')
        
        body = email_content.get('body', '')
        
        # Extrair campos estruturados do corpo do e-mail
        patterns = {
            'reporter_name': r'Nome do Solicitante:\s*(.+)',
            'reporter_email': r'E-mail do Solicitante:\s*(.+)',
            'phone': r'Telefone de Contato:\s*(.+)',
            'priority': r'Prioridade:\s*(BAIXA|MEDIA|ALTA|URGENTE)',
            'description': r'Descrição Detalhada do Problema/Solicitação:\s*(.*?)(?=\n\w+:|$)',
            'impact': r'Impacto \(se incidente\):\s*(.*?)(?=\n\w+:|$)'
        }
        
        for field, pattern in patterns.items():
            match = re.search(pattern, body, re.IGNORECASE | re.DOTALL)
            if match:
                value = match.group(1).strip()
                if field == 'priority':
                    priority_map = {
                        'BAIXA': 'Low',
                        'MEDIA': 'Medium', 
                        'ALTA': 'High',
                        'URGENTE': 'Highest'
                    }
                    parsed_data[field] = priority_map.get(value.upper(), 'Medium')
                else:
                    parsed_data[field] = value
        
        # Se não encontrou descrição estruturada, usa o corpo todo
        if not parsed_data['description']:
            parsed_data['description'] = body
            
        return parsed_data
    
    def create_jira_issue(self, parsed_data):
        """
        Cria um chamado no Jira usando a API REST
        """
        url = f"{self.jira_url}/rest/api/3/issue"
        
        headers = {
            'Authorization': f'Basic {self.jira_auth}',
            'Content-Type': 'application/json'
        }
        
        # Monta a descrição completa
        description_parts = [parsed_data['description']]
        
        if parsed_data['reporter_name']:
            description_parts.append(f"\n*Solicitante:* {parsed_data['reporter_name']}")
        if parsed_data['reporter_email']:
            description_parts.append(f"*E-mail:* {parsed_data['reporter_email']}")
        if parsed_data['phone']:
            description_parts.append(f"*Telefone:* {parsed_data['phone']}")
        if parsed_data['impact']:
            description_parts.append(f"\n*Impacto:* {parsed_data['impact']}")
        
        full_description = '\n'.join(description_parts)
        
        issue_data = {
            "fields": {
                "project": {
                    "key": self.project_key
                },
                "summary": parsed_data['summary'],
                "description": {
                    "type": "doc",
                    "version": 1,
                    "content": [
                        {
                            "type": "paragraph",
                            "content": [
                                {
                                    "type": "text",
                                    "text": full_description
                                }
                            ]
                        }
                    ]
                },
                "issuetype": {
                    "name": parsed_data['issue_type']
                },
                "priority": {
                    "name": parsed_data['priority']
                }
            }
        }
        
        try:
            response = requests.post(url, headers=headers, json=issue_data)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            raise Exception(f"Erro ao criar chamado no Jira: {str(e)}")
    
    def connect_to_email(self, email_server, email_username, email_password, use_ssl=True):
        """
        Conecta ao servidor de e-mail via IMAP
        """
        try:
            if use_ssl:
                mail = imaplib.IMAP4_SSL(email_server)
            else:
                mail = imaplib.IMAP4(email_server)
            
            mail.login(email_username, email_password)
            return mail
        except Exception as e:
            raise Exception(f"Erro ao conectar ao e-mail: {str(e)}")
    
    def fetch_unread_emails(self, mail_connection, folder='INBOX'):
        """
        Busca e-mails não lidos
        """
        try:
            mail_connection.select(folder)
            status, messages = mail_connection.search(None, 'UNSEEN')
            
            if status != 'OK':
                return []
            
            email_ids = messages[0].split()
            emails = []
            
            for email_id in email_ids:
                status, msg_data = mail_connection.fetch(email_id, '(RFC822)')
                if status == 'OK':
                    email_body = msg_data[0][1]
                    email_message = email.message_from_bytes(email_body)
                    
                    # Decodificar assunto
                    subject = decode_header(email_message["Subject"])[0][0]
                    if isinstance(subject, bytes):
                        subject = subject.decode()
                    
                    # Extrair corpo do e-mail
                    body = ""
                    if email_message.is_multipart():
                        for part in email_message.walk():
                            if part.get_content_type() == "text/plain":
                                body = part.get_payload(decode=True).decode()
                                break
                    else:
                        body = email_message.get_payload(decode=True).decode()
                    
                    emails.append({
                        'id': email_id.decode(),
                        'subject': subject,
                        'body': body,
                        'from': email_message["From"],
                        'date': email_message["Date"]
                    })
            
            return emails
        except Exception as e:
            raise Exception(f"Erro ao buscar e-mails: {str(e)}")

@email_integration_bp.route('/process-emails', methods=['POST'])
def process_emails():
    """
    Endpoint para processar e-mails e criar chamados no Jira
    """
    try:
        data = request.get_json()
        
        # Configurações obrigatórias
        required_fields = [
            'jira_url', 'jira_username', 'jira_api_token', 'project_key',
            'email_server', 'email_username', 'email_password'
        ]
        
        for field in required_fields:
            if field not in data:
                return jsonify({'error': f'Campo obrigatório ausente: {field}'}), 400
        
        # Inicializar integrador
        integrator = EmailJiraIntegrator(
            data['jira_url'],
            data['jira_username'], 
            data['jira_api_token'],
            data['project_key']
        )
        
        # Conectar ao e-mail
        mail = integrator.connect_to_email(
            data['email_server'],
            data['email_username'],
            data['email_password'],
            data.get('use_ssl', True)
        )
        
        # Buscar e-mails não lidos
        emails = integrator.fetch_unread_emails(mail, data.get('folder', 'INBOX'))
        
        results = []
        for email_data in emails:
            try:
                # Fazer parse do e-mail
                parsed_data = integrator.parse_email_content(email_data)
                
                # Criar chamado no Jira
                jira_response = integrator.create_jira_issue(parsed_data)
                
                results.append({
                    'email_id': email_data['id'],
                    'email_subject': email_data['subject'],
                    'jira_issue_key': jira_response.get('key'),
                    'jira_issue_id': jira_response.get('id'),
                    'status': 'success'
                })
                
                # Marcar e-mail como lido (opcional)
                # mail.store(email_data['id'], '+FLAGS', '\\Seen')
                
            except Exception as e:
                results.append({
                    'email_id': email_data['id'],
                    'email_subject': email_data['subject'],
                    'error': str(e),
                    'status': 'error'
                })
        
        mail.close()
        mail.logout()
        
        return jsonify({
            'processed_emails': len(emails),
            'results': results
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@email_integration_bp.route('/test-connection', methods=['POST'])
def test_connection():
    """
    Endpoint para testar as conexões com e-mail e Jira
    """
    try:
        data = request.get_json()
        
        results = {
            'email_connection': False,
            'jira_connection': False,
            'errors': []
        }
        
        # Testar conexão com e-mail
        try:
            integrator = EmailJiraIntegrator('', '', '', '')
            mail = integrator.connect_to_email(
                data['email_server'],
                data['email_username'],
                data['email_password'],
                data.get('use_ssl', True)
            )
            mail.close()
            mail.logout()
            results['email_connection'] = True
        except Exception as e:
            results['errors'].append(f"Erro na conexão com e-mail: {str(e)}")
        
        # Testar conexão com Jira
        try:
            jira_auth = base64.b64encode(f"{data['jira_username']}:{data['jira_api_token']}".encode()).decode()
            headers = {
                'Authorization': f'Basic {jira_auth}',
                'Content-Type': 'application/json'
            }
            
            # Testar com endpoint de informações do usuário
            response = requests.get(f"{data['jira_url']}/rest/api/3/myself", headers=headers)
            response.raise_for_status()
            results['jira_connection'] = True
        except Exception as e:
            results['errors'].append(f"Erro na conexão com Jira: {str(e)}")
        
        return jsonify(results)
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500


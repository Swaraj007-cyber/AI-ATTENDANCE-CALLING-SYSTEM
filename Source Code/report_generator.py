from fpdf import FPDF
import os
import datetime

class PDF(FPDF):
    def header(self):
        # Arial bold 15
        self.set_font('Arial', 'B', 15)
        # Title
        self.cell(0, 10, 'Automated Attendance System - Summary Report', 0, 1, 'C')
        self.ln(10)

    def footer(self):
        # Position at 1.5 cm from bottom
        self.set_y(-15)
        # Arial italic 8
        self.set_font('Arial', 'I', 8)
        # Page number
        self.cell(0, 10, f'Page {self.page_no()}', 0, 0, 'C')

def generate_pdf_report(records, total_absent, calls_made, emails_sent, origin_excel_path):
    """
    Generates a PDF report saving it next to the Excel sheet.
    records is a list of dicts with: name, reached_via_call, reached_via_email, reason
    """
    pdf = PDF()
    pdf.add_page()
    
    # Run Info
    pdf.set_font("Arial", 'B', 12)
    pdf.cell(0, 10, f"Date generated: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", 0, 1)
    
    pdf.set_font("Arial", '', 11)
    pdf.cell(0, 8, f"Total Absent Students: {total_absent}", 0, 1)
    pdf.cell(0, 8, f"Phone Calls Successfully Initiated: {calls_made}", 0, 1)
    pdf.cell(0, 8, f"Warning Emails Sent: {emails_sent}", 0, 1)
    pdf.ln(5)
    
    # Table Header
    pdf.set_font("Arial", 'B', 11)
    # Col widths: Name(40), Actions(40), Reason Context(110)
    pdf.cell(40, 10, "Student Name", 1)
    pdf.cell(40, 10, "Actions Taken", 1)
    pdf.cell(110, 10, "Extracted Reason / Status", 1)
    pdf.ln()
    
    # Table Content
    pdf.set_font("Arial", '', 10)
    for row in records:
        name = row.get("name", "Unknown")[:20]
        
        actions_list = []
        if row.get("call_placed"):
            actions_list.append("Call")
        if row.get("email_sent"):
            actions_list.append("Email")
            
        actions = "+".join(actions_list) if actions_list else "None"
        reason = row.get("reason", "No reason recorded")[:70] # limit length slightly for table
        
        pdf.cell(40, 10, name, 1)
        pdf.cell(40, 10, actions, 1)
        pdf.cell(110, 10, reason, 1)
        pdf.ln()

    # Determine Path
    base, _ = os.path.splitext(origin_excel_path)
    output_path = f"{base}_summary_report.pdf"
    
    pdf.output(output_path)
    return output_path

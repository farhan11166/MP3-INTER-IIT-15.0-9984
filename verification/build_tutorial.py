"""Build the illustrated tutorial using reportlab."""
from pathlib import Path
import csv,json
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image, Table, TableStyle, PageBreak
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors
from reportlab.lib.utils import ImageReader

HERE=Path(__file__).resolve().parent
s=json.loads((HERE/'outputs/summary.json').read_text())
styles=getSampleStyleSheet()
styles['BodyText'].fontSize=11
styles['BodyText'].leading=16
styles['Title'].textColor=colors.HexColor('#133a52')
story=[]
def p(text): story.extend([Paragraph(text,styles['BodyText']),Spacer(1,10)])
def title(n,text): story.append(Paragraph(f'{n} / {text}',styles['Title']));story.append(Spacer(1,14))
def pic(name,width=340):
    path=HERE/'images'/name
    w,h=ImageReader(str(path)).getSize()
    story.append(Image(str(path),width=width,height=width*h/w));story.append(Spacer(1,10))
def table(rows,widths):
    t=Table([[Paragraph(str(v),styles['BodyText']) for v in row] for row in rows],colWidths=widths)
    t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#e0edf3')),('VALIGN',(0,0),(-1,-1),'TOP'),('GRID',(0,0),(-1,-1),.4,colors.lightgrey),('TOPPADDING',(0,0),(-1,-1),7),('BOTTOMPADDING',(0,0),(-1,-1),7)]))
    story.extend([t,Spacer(1,12)])

title('01','What we are verifying')
p('<b>Question:</b> Does our existing backtest reproduce the historical value of VFIAX, using an independent fund source?')
p('We used the production run_backtest function, then compared it with a separate reconstruction from Vanguard daily NAV and distribution records. The starting investment is $10,000. No sale, advisory fee or investor tax is applied. Fund expenses are already included in NAV.')
table([['Check','Coverage','Result'],['Same-cache calculation','158 valuations','Matches to floating-point precision'],['Independent daily history','May 16-Dec 31, 2025','REVIEW: daily discrepancies'],['Independent annual returns','2017-2025','4 of 9 within published rounding'],['All other assets / earlier days','Not checked here','Still pending']],[140,170,185])
p('<b>Most important finding:</b> the engine finishes at $11,575.44 and the issuer reconstruction at $11,574.96. That small final gap hides a $112.97 difference on June 24, 2025. Final-value agreement alone is insufficient.')
p('This tutorial shows the completed check and how to rerun it. Actual source screenshots follow. Do not present this as full project approval.')
story.append(PageBreak())
title('02','Find the independent evidence')
p('1. Open the Vanguard VFIAX page linked on the last page. Confirm the exact share class: Vanguard 500 Index Fund Admiral Shares.\n2. Under Performance, select Annually. Use TOTAL RETURN BY NAV, not capital return or the S&amp;P 500 benchmark.')
pic('01_vanguard_annual.png',330)
p('Actual screenshot captured November 15, 2026. The 2022 issuer return is -18.15%. The annual table is saved in sources/vanguard_annual_table.txt.')
story.append(PageBreak())
title('03','Rebuild the daily investment')
p('3. Open Price &amp; distributions. The accessible daily NAV table covers 18 months. We saved its overlapping 2025 history and the distribution table in sources/. Older daily 2022 NAV was not available in this view.')
pic('02_vanguard_prices.png',290)
p('4. Start with shares = 10,000 / first NAV. On each Vanguard reinvestment date, add shares = existing shares x distribution per share / reinvestment price. Each day, reference value = shares x NAV.')
p('Use fractional shares without rounding during calculation. No additional deposits or withdrawals. For other assets, confirm ex-date, payable-date and reinvestment conventions before reusing this model. Never add dividends again to adjusted closes.')
story.append(PageBreak())
title('04','Run it and read the files')
p('5. In VS Code, open MP3-INTER-IIT-15.0-9984. Choose Terminal &gt; New Terminal. Make sure the terminal is in that project folder. Run this single line:')
p('<font face="Courier">python verification/run_verification.py</font>')
p('No trailing backslash or extra --. The verification uses Python standard-library code and the saved evidence, so pandas and internet access are not required.')
table([['Open this file under verification/','What to inspect'],['outputs/report.md','Short verdict and the remaining work.'],['outputs/daily_comparison.csv','One row per date: NAV, distribution, shares, reference value, engine value and gaps.'],['outputs/annual_comparison.csv','Engine vs published annual total return.'],['outputs/summary.json','Window, risk figures, assumptions and SHA-256 hashes for reproducibility.']],[235,260])
p('6. In daily_comparison.csv, sort by the absolute gap_bps. A positive gap means the engine is above the issuer reconstruction. A negative gap means it is below. gap_bps = (engine / reference - 1) x 10,000.')
p('7. Inspect June 23-25, 2025. Vanguard NAV rises from 557.58 to 563.80 on June 24, while the cached engine value repeats June 23. June 25 is close again. This suggests a source-history discrepancy; the original cause remains unconfirmed.')
p('All 158 dates align. This checks date coverage between the two sources, not an independently supplied exchange calendar.')
story.append(PageBreak())
title('05','Review the result with bhaiya')
annual=list(csv.DictReader((HERE/'outputs/annual_comparison.csv').open()))
table([['Year','Engine return','Issuer return','Gap (bp)']]+[[r['year'],f"{float(r['engine_return']):.4%}",f"{float(r['issuer_return']):.2%}",f"{float(r['gap_bps']):+.3f}"] for r in annual],[70,145,145,135])
p('8. Published annual returns have two decimal percentage places: rounding alone permits a 0.5 bp gap. This is a rounding check, not an agreed business acceptance threshold. 2022 differs by -1.391 bp; 2020 by -5.456 bp. Investigate these differences.')
p(f"Independent daily-window maximum drawdown: {s['reference_max_drawdown']:.4%}; engine: {s['engine_max_drawdown']:.4%}. Volatility: {s['reference_volatility']:.4%} vs {s['engine_volatility']:.4%}. Volatility uses sample standard deviation of daily returns x sqrt(252). These are short-window measurements, not ten-year estimates.")
p('9. Show the daily exception and ask the finance architect to confirm the reference convention and acceptable tolerance. Recheck the suspect date with a fresh independent NAV record, then correct only the proven bad input and rerun. Preserve the original cache for audit.')
p('10. After VFIAX is accepted, repeat for FNCMX, then the other holdings. Obtain earlier issuer daily records before claiming 2016-2025 daily verification. Separately test costs, taxes and CI/PI/RI decisions after underlying asset histories are confirmed.')
p('Source: <link href="'+s['reference_source']+'" color="blue">Vanguard VFIAX product page</link>. Captured November 15, 2026. Raw tables and screenshots are stored with this tutorial. Production backtest code and market cache were not changed.')

def footer(c,d):
    c.setFont('Helvetica',9);c.setFillColor(colors.grey)
    c.drawString(42,24,'MP3 | Historical verification | VFIAX | Review required')
    c.drawRightString(553,24,str(d.page))
SimpleDocTemplate(str(HERE/'verification_tutorial.pdf'),pagesize=(595,842),rightMargin=50,leftMargin=50,topMargin=38,bottomMargin=42).build(story,onFirstPage=footer,onLaterPages=footer)

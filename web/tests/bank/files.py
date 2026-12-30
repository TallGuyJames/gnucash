"""Made-up bank files."""


def ofx(rows, account="000111222", card=False, balance="100.00", currency="USD", bank="999000111"):
    """SGML style. rows: (date, amount, fitid, name[, memo])"""
    kind = "CC" if card else ""
    source = (f"<CCACCTFROM><ACCTID>{account}</CCACCTFROM>" if card else
              f"<BANKACCTFROM><BANKID>{bank}<ACCTID>{account}<ACCTTYPE>CHECKING</BANKACCTFROM>")
    body = "\n".join(
        f"<STMTTRN>\n<TRNTYPE>OTHER\n<DTPOSTED>{day.replace('-', '')}120000[-5:EST]\n<TRNAMT>{value}\n"
        f"<FITID>{fitid}\n<NAME>{name}\n<MEMO>{memo[0] if memo else ''}\n</STMTTRN>"
        for day, value, fitid, name, *memo in rows)
    group = "CREDITCARDMSGSRSV1" if card else "BANKMSGSRSV1"
    return (f"OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nSECURITY:NONE\nENCODING:USASCII\nCHARSET:1252\n"
            f"COMPRESSION:NONE\nOLDFILEUID:NONE\nNEWFILEUID:NONE\n\n<OFX><SIGNONMSGSRSV1><SONRS><STATUS><CODE>0"
            f"<SEVERITY>INFO</STATUS><DTSERVER>20260201<LANGUAGE>ENG</SONRS></SIGNONMSGSRSV1>"
            f"<{group}><{kind}STMTTRNRS><TRNUID>1<{kind}STMTRS><CURDEF>{currency}{source}"
            f"<BANKTRANLIST><DTSTART>20260101<DTEND>20260131\n{body}\n</BANKTRANLIST>"
            f"<LEDGERBAL><BALAMT>{balance}<DTASOF>20260131</LEDGERBAL></{kind}STMTRS></{kind}STMTTRNRS></{group}>"
            f"</OFX>\n").encode("cp1252")


JANUARY = [
    ("2026-01-05", "-4.50", "F1", "CORNER CAFE"),
    ("2026-01-05", "-4.50", "F2", "CORNER CAFE"),
    ("2026-01-09", "-62.10", "F3", "GREEN GROCER", "Card 1234"),
    ("2026-01-15", "2500.00", "F4", "EMPLOYER PAY"),
]

"""Suddivisione del testo estratto in chunk per pagina."""

def token_chunks(text, encoding, config):
    tokens = encoding.encode(text, disallowed_special=())
    start = 0
    while start < len(tokens):
        end = min(start + config.target_tokens, len(tokens))
        while end > start:
            try:
                value = encoding.decode_bytes(tokens[start:end]).decode('utf-8')
                break
            except UnicodeDecodeError as exc:
                if exc.start == 0:
                    start += 1
                else:
                    end -= 1
        if end <= start:
            raise ValueError('Impossibile creare un chunk UTF-8 valido')
        yield value
        if end == len(tokens):
            break
        start = max(start + 1, end - config.overlap_tokens)


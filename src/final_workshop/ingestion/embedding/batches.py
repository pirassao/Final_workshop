"""Creazione di embedding per chunk, tramite il client condiviso."""


def embed_chunks(chunks, client, *, batch_size=32):
    if batch_size < 1:
        raise ValueError('La dimensione del batch deve essere positiva.')
    result = []
    for start in range(0, len(chunks), batch_size):
        batch = chunks[start:start + batch_size]
        texts = [chunk['text'] for chunk in batch]
        if any(not isinstance(text, str) or not text.strip() for text in texts):
            raise ValueError('Impossibile indicizzare un chunk senza testo.')
        vectors = client.embed(texts)
        if len(vectors) != len(batch):
            raise ValueError('Numero di embedding diverso dal numero di chunk.')
        result.extend(zip(batch, vectors))
    return result

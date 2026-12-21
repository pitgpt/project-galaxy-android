-- Synthetic data generated and backed up by PR #154 at a6164e1.
-- Test encryption key: 32 ASCII v bytes. No production data.
BEGIN TRANSACTION;
CREATE TABLE lila_character_profiles (
                        owner_key TEXT PRIMARY KEY NOT NULL,
                        nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                        ciphertext BLOB NOT NULL
                    ) WITHOUT ROWID;
INSERT INTO "lila_character_profiles" VALUES('0843ac5755cfb149786bdd60ea9c912d8d2a549acefa0651987b69be19227227',X'A596AD11B107A464C40B5307',X'FEC525DAD8B748294A9F1ECA7D3F71C73E723CE82A24A9FC729268A64E44BF296B02D262C32D901B0F09603D564670719825ACEB5C7833177FC27C70DBE15C061664327FB7C1F4');
INSERT INTO "lila_character_profiles" VALUES('aec086ad46446da90740b4d16f47549689463ff226752a3b1a534ffcedfb6d5f',X'287B450055B9B8FE92583F9E',X'74A62A91F706BFCDCD6C9D4B46D85394533D84A3DFF0CADBDD5E2FE7B85E603906D37CD5AF4F2CC80AF9E6847677EC81040291FD64A0E4F4793B09759D2EC1C050933EB1');
CREATE TABLE lila_conversation_models (
                        owner_key TEXT NOT NULL,
                        conversation_key TEXT NOT NULL,
                        provider_key TEXT NOT NULL,
                        nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                        ciphertext BLOB NOT NULL,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL,
                        PRIMARY KEY(owner_key, conversation_key)
                    ) WITHOUT ROWID;
CREATE TABLE lila_memories (
                            owner_key TEXT NOT NULL,
                            memory_key TEXT NOT NULL,
                            nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                            ciphertext BLOB NOT NULL,
                            created_at_ms INTEGER NOT NULL,
                            updated_at_ms INTEGER NOT NULL,
                            PRIMARY KEY(owner_key, memory_key)
                        ) WITHOUT ROWID;
INSERT INTO "lila_memories" VALUES('0843ac5755cfb149786bdd60ea9c912d8d2a549acefa0651987b69be19227227','0a902146e9002157ccd4633043b8aa65643d2bb22b172327f438bc9b18f41db8',X'F67939BE013D7D3954AE99FE',X'6BDA48B84BD508C90E3E4D3F0727EE75B505D7FFA42C57573CD09E5512A2DCE2D76130FBD3671875645EDC54A9BABCC80E5AF1E5E647740BABA1E81082E39F92EC3C0B12C0CE16',1796729155172,1796729155172);
INSERT INTO "lila_memories" VALUES('aec086ad46446da90740b4d16f47549689463ff226752a3b1a534ffcedfb6d5f','0a902146e9002157ccd4633043b8aa65643d2bb22b172327f438bc9b18f41db8',X'489417B521F86786C58C4531',X'92D97F14F3E724E302E6A67B12F25C62797EBBCABA9A1D154E8C50B70371EAE9A437B818C332BBEBB206BFC4394E5BC35E42C1BD4D80164BFFD1B10683BDB4C6F3C442F30FD3A37D',1796729155170,1796729155170);
CREATE TABLE lila_memory_terms (
                        owner_key TEXT NOT NULL,
                        memory_key TEXT NOT NULL,
                        term_key TEXT NOT NULL,
                        PRIMARY KEY(owner_key, term_key, memory_key),
                        FOREIGN KEY(owner_key, memory_key)
                            REFERENCES lila_memories(owner_key, memory_key)
                            ON DELETE CASCADE
                    ) WITHOUT ROWID;
INSERT INTO "lila_memory_terms" VALUES('0843ac5755cfb149786bdd60ea9c912d8d2a549acefa0651987b69be19227227','0a902146e9002157ccd4633043b8aa65643d2bb22b172327f438bc9b18f41db8','0030e712500ac634bcd30912eaa140933f5432a254b538670cc8f972d74e4c3c');
INSERT INTO "lila_memory_terms" VALUES('0843ac5755cfb149786bdd60ea9c912d8d2a549acefa0651987b69be19227227','0a902146e9002157ccd4633043b8aa65643d2bb22b172327f438bc9b18f41db8','3eb12914019ddeb65a672cc54e03539dbe2b8c5b31fe5df9d547090984d74252');
INSERT INTO "lila_memory_terms" VALUES('0843ac5755cfb149786bdd60ea9c912d8d2a549acefa0651987b69be19227227','0a902146e9002157ccd4633043b8aa65643d2bb22b172327f438bc9b18f41db8','bd5f35d42579d5cb356d1172e4bfce1d54b1b12bd8bc923ced33a7bb759ed85f');
INSERT INTO "lila_memory_terms" VALUES('aec086ad46446da90740b4d16f47549689463ff226752a3b1a534ffcedfb6d5f','0a902146e9002157ccd4633043b8aa65643d2bb22b172327f438bc9b18f41db8','604af34d9ad47ae6f14b855f6327a562eca24401e4570595c4fce127cd2170c5');
INSERT INTO "lila_memory_terms" VALUES('aec086ad46446da90740b4d16f47549689463ff226752a3b1a534ffcedfb6d5f','0a902146e9002157ccd4633043b8aa65643d2bb22b172327f438bc9b18f41db8','8b37250692e9aaf8c408f2b962c8e536861a6f1988ed76ffa745bc7a78906bfb');
INSERT INTO "lila_memory_terms" VALUES('aec086ad46446da90740b4d16f47549689463ff226752a3b1a534ffcedfb6d5f','0a902146e9002157ccd4633043b8aa65643d2bb22b172327f438bc9b18f41db8','e004aaf811b0ee3cbcf403e49d7cab1262279ccba751e0bb868c6230a423e6f7');
CREATE TABLE lila_messages (
                            owner_key TEXT NOT NULL,
                            conversation_key TEXT NOT NULL,
                            sequence INTEGER NOT NULL CHECK(sequence > 0),
                            role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                            nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                            ciphertext BLOB NOT NULL,
                            created_at_ms INTEGER NOT NULL,
                            PRIMARY KEY(owner_key, conversation_key, sequence)
                        ) WITHOUT ROWID;
INSERT INTO "lila_messages" VALUES('0843ac5755cfb149786bdd60ea9c912d8d2a549acefa0651987b69be19227227','3c862a1683e4800f3eed8d9c03b3ab2ed199f47d5284e6d39f99989831bb0db7',1,'user',X'0F46B7A8850BA3177886BC4A',X'7B337B974C593CB0B008B6FB19BCF14A77FA6AF9E332548FFAC4D7A2851C69',1796729155172);
INSERT INTO "lila_messages" VALUES('0843ac5755cfb149786bdd60ea9c912d8d2a549acefa0651987b69be19227227','3c862a1683e4800f3eed8d9c03b3ab2ed199f47d5284e6d39f99989831bb0db7',2,'assistant',X'1BB5BC34E73E93CD90ABAC7C',X'6D844B0B7240320C753E13CB5D2159165616F326A876E936F9E998EBBB',1796729155172);
INSERT INTO "lila_messages" VALUES('aec086ad46446da90740b4d16f47549689463ff226752a3b1a534ffcedfb6d5f','3c862a1683e4800f3eed8d9c03b3ab2ed199f47d5284e6d39f99989831bb0db7',1,'user',X'E5042387B0F6E58FFE540074',X'425982A214A82DDE529E0E0F67C2A27B4C13BDB56244EDF54060AF22D1F601',1796729155170);
INSERT INTO "lila_messages" VALUES('aec086ad46446da90740b4d16f47549689463ff226752a3b1a534ffcedfb6d5f','3c862a1683e4800f3eed8d9c03b3ab2ed199f47d5284e6d39f99989831bb0db7',2,'assistant',X'DC94345886EF79A369C5A1A2',X'CC46F4A904EFF749EAE0A14A1C07EE4F0E0256FAF998D9712BECB0F23B',1796729155170);
CREATE TABLE lila_meta (
                            singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                            key_check BLOB NOT NULL
                        );
INSERT INTO "lila_meta" VALUES(1,X'A08A24184AFB6E343C176080196D49E3C4B0AE36DAA61B1D4F3213A4989E87B0');
CREATE TABLE lila_providers (
                        owner_key TEXT NOT NULL,
                        provider_key TEXT NOT NULL,
                        nonce BLOB NOT NULL CHECK(length(nonce) = 12),
                        ciphertext BLOB NOT NULL,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL,
                        PRIMARY KEY(owner_key, provider_key)
                    ) WITHOUT ROWID;
CREATE TABLE lila_turn_metadata (
                        owner_key TEXT NOT NULL,
                        conversation_key TEXT NOT NULL,
                        assistant_sequence INTEGER NOT NULL CHECK(assistant_sequence > 0),
                        provider_id TEXT CHECK(provider_id IS NULL OR length(provider_id) BETWEEN 1 AND 64),
                        model_id TEXT CHECK(model_id IS NULL OR length(model_id) BETWEEN 1 AND 256),
                        PRIMARY KEY(owner_key, conversation_key, assistant_sequence),
                        FOREIGN KEY(owner_key, conversation_key, assistant_sequence)
                            REFERENCES lila_messages(owner_key, conversation_key, sequence)
                            ON DELETE CASCADE,
                        CHECK(provider_id IS NOT NULL OR model_id IS NOT NULL)
                    ) WITHOUT ROWID;
INSERT INTO "lila_turn_metadata" VALUES('0843ac5755cfb149786bdd60ea9c912d8d2a549acefa0651987b69be19227227','3c862a1683e4800f3eed8d9c03b3ab2ed199f47d5284e6d39f99989831bb0db7',2,'test','synthetic');
INSERT INTO "lila_turn_metadata" VALUES('aec086ad46446da90740b4d16f47549689463ff226752a3b1a534ffcedfb6d5f','3c862a1683e4800f3eed8d9c03b3ab2ed199f47d5284e6d39f99989831bb0db7',2,'test','synthetic');
CREATE TABLE lila_turn_requests (
                        owner_key TEXT NOT NULL,
                        request_key TEXT NOT NULL,
                        conversation_key TEXT NOT NULL,
                        request_digest TEXT NOT NULL,
                        state TEXT NOT NULL CHECK(state IN ('pending', 'completed')),
                        response_nonce BLOB,
                        response_ciphertext BLOB,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL,
                        PRIMARY KEY(owner_key, request_key),
                        CHECK(
                            (state='pending' AND response_nonce IS NULL AND response_ciphertext IS NULL)
                            OR
                            (state='completed' AND response_nonce IS NOT NULL
                                AND length(response_nonce)=12 AND response_ciphertext IS NOT NULL)
                        )
                    ) WITHOUT ROWID;
CREATE INDEX idx_lila_memory_terms_owner_memory ON lila_memory_terms(owner_key, memory_key);
COMMIT;
PRAGMA user_version=7;

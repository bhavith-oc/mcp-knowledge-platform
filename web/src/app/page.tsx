import { CorpusPanel } from "@/components/CorpusPanel";
import { SearchPanel } from "@/components/SearchPanel";
import { ReadinessPanel } from "@/components/ReadinessPanel";
import { countMethods, readServices, readWireView } from "@/lib/schema";
import styles from "./specimen.module.css";

export default function SpecimenSheet() {
  const services = readServices();
  const wire = readWireView();
  const methodCount = countMethods();

  return (
    <div className={styles.sheet}>
      <header className={styles.masthead}>
        <span className={styles.mark}>
          knowledge<span className={styles.markVersion}>.v1</span>
        </span>
        <dl className={styles.mastheadMeta}>
          <div>
            <dt className="sr-only">Services</dt>
            <dd>{services.length} services</dd>
          </div>
          <div>
            <dt className="sr-only">Methods</dt>
            <dd>{methodCount} methods</dd>
          </div>
          <div>
            <dt className="sr-only">Phase</dt>
            <dd>Phase 4 · retrieval</dd>
          </div>
        </dl>
      </header>

      <main id="main">
        <section className={styles.hero}>
          <div className={styles.enter}>
            <h1 className={styles.thesis}>
              Nothing here
              <span className={styles.thesisQuiet}>was typed by hand.</span>
            </h1>
            <p className={styles.lede}>
              Every name, type and number on this page was read at render time from the
              Protobuf descriptors that <code>buf generate</code> produced, and the data
              below arrived through the clients generated from the same files.{" "}
              <span className={styles.ledeStrong}>
                Change a .proto file, regenerate, and this page changes with it.
              </span>{" "}
              One definition feeds the web client, the Python server and, from Phase 11,
              the MCP tools that AI agents call.
            </p>
          </div>

          <div className={styles.enter} style={{ animationDelay: "120ms" }}>
            <ReadinessPanel />
          </div>
        </section>

        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <h2 className={styles.eyebrow}>Corpus</h2>
            <p className={styles.sectionNote}>
              Live, over <code>ListKnowledgeBases</code>, <code>ListDocuments</code> and{" "}
              <code>StartIngestion</code>. Scoped to the signed-in principal&rsquo;s
              organization by the server, which is why no request on this page names a
              tenant.
            </p>
          </div>
          <CorpusPanel />
        </section>

        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <h2 className={styles.eyebrow}>Retrieval</h2>
            <p className={styles.sectionNote}>
              Dense retrieval over <code>Search</code>. The query is embedded with the same
              model as the passages, and nearest neighbours are found inside the index with
              the tenant filter applied before scoring &mdash; never after. Every stage is
              measured, so a slow answer says which part was slow.
            </p>
          </div>
          <SearchPanel />
        </section>

        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <h2 className={styles.eyebrow}>Service surface</h2>
            <p className={styles.sectionNote}>
              Every method the contract declares. Those not yet built answer{" "}
              <code>unimplemented</code> rather than vanishing, so a client discovers the
              whole surface and learns what is ready from the response.
            </p>
          </div>

          <div className={styles.services}>
            {services.map((service, index) => (
              <article
                key={service.name}
                className={`${styles.service} ${styles.enter}`}
                style={{ animationDelay: `${index * 80}ms` }}
              >
                <h3 className={styles.serviceName}>
                  {service.name}
                  <span className={styles.serviceCount}>{service.methods.length} rpc</span>
                </h3>
                <ul className={styles.methodList}>
                  {service.methods.map((method) => (
                    <li key={method.name} className={styles.method}>
                      <p className={styles.methodName}>
                        {method.name}
                        {method.streaming && <span className={styles.streamTag}>stream</span>}
                      </p>
                      <p className={styles.methodSignature}>
                        {method.input}
                        <span className={styles.arrow} aria-hidden>
                          →
                        </span>
                        <span className="sr-only">returns</span>
                        {method.output}
                      </p>
                      <p className={styles.methodPath}>{method.path}</p>
                    </li>
                  ))}
                </ul>
              </article>
            ))}
          </div>
        </section>

        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <h2 className={styles.eyebrow}>Wire view</h2>
            <p className={styles.sectionNote}>
              Field numbers, not field names, are what travel over the network. Rename a
              field and old clients keep working. Renumber one and they silently misread
              every message. Cardinality says whether &ldquo;unset&rdquo; is even
              distinguishable from zero.
            </p>
          </div>

          <div className={styles.wire}>
            <div className={styles.wireCaption}>
              <span>message {wire.name}</span>
              <span className={styles.wireCaptionNote}>
                read from SearchRequestSchema at render time
              </span>
            </div>
            <table className={styles.wireTable}>
              <thead>
                <tr>
                  <th scope="col">No.</th>
                  <th scope="col">Field</th>
                  <th scope="col">Type</th>
                  <th scope="col">Cardinality</th>
                </tr>
              </thead>
              <tbody>
                {wire.fields.map((field) => (
                  <tr key={field.number}>
                    <td className={styles.fieldNumber}>{field.number}</td>
                    <td className={styles.fieldName}>{field.name}</td>
                    <td className={styles.fieldType}>{field.type}</td>
                    <td className={styles.fieldCardinality}>{field.cardinality}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <dl className={styles.colophon}>
          <div>
            <dt className={styles.colophonTerm}>Contract</dt>
            <dd>
              Five <code>.proto</code> files under <code>proto/knowledge/v1</code>, linted
              and checked for breaking changes by Buf on every commit.
            </dd>
          </div>
          <div>
            <dt className={styles.colophonTerm}>Clients</dt>
            <dd>
              Generated for TypeScript and Python. Neither is edited by hand; CI fails if
              they drift from the schema.
            </dd>
          </div>
          <div>
            <dt className={styles.colophonTerm}>Not yet built</dt>
            <dd>
              Answer generation, hybrid retrieval, reranking and MCP. Phases 0 to 4 ship the
              contract, the canonical store, ingestion, and dense retrieval end to end.
            </dd>
          </div>
        </dl>
      </main>
    </div>
  );
}

import { useState, useEffect } from 'react'

function PdfViewerModal({ isOpen, onClose, pdfUrl, title }) {
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  // Determine if this is an image based on file extension or title
  const isImage = title && /\.(jpg|jpeg|png|gif|webp)$/i.test(title)

  useEffect(() => {
    if (isOpen) {
      setLoading(true)
      setError(null)
    }
  }, [isOpen, pdfUrl])

  if (!isOpen) return null

  const handleBackdropClick = (e) => {
    if (e.target === e.currentTarget) {
      onClose()
    }
  }

  const handleDownload = () => {
    const link = document.createElement('a')
    link.href = pdfUrl
    link.download = title || 'document.pdf'
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
  }

  return (
    <div
      className="fixed inset-0 bg-black bg-opacity-50 z-50 flex items-center justify-center p-4"
      onClick={handleBackdropClick}
    >
      <div className="bg-white rounded-lg shadow-xl w-full max-w-5xl h-[90vh] flex flex-col">
        {/* Header */}
        <div className="flex items-center justify-between px-4 py-3 border-b bg-gray-50 rounded-t-lg">
          <h3 className="text-lg font-medium text-gray-900 truncate">
            {title || 'Document'}
          </h3>
          <div className="flex items-center gap-2">
            <button
              onClick={handleDownload}
              className="px-3 py-1.5 text-sm bg-gray-100 hover:bg-gray-200 text-gray-700 rounded-md transition-colors flex items-center gap-1"
            >
              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
              </svg>
              Telecharger
            </button>
            <button
              onClick={onClose}
              className="p-1.5 text-gray-500 hover:text-gray-700 hover:bg-gray-100 rounded-md transition-colors"
            >
              <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>
        </div>

        {/* Content */}
        <div className="flex-1 relative bg-gray-100 overflow-hidden">
          {loading && (
            <div className="absolute inset-0 flex items-center justify-center bg-gray-100 z-10">
              <div className="flex flex-col items-center gap-2">
                <div className="w-8 h-8 border-2 border-dhl-red border-t-transparent rounded-full animate-spin"></div>
                <span className="text-sm text-gray-600">Chargement...</span>
              </div>
            </div>
          )}
          {error && (
            <div className="absolute inset-0 flex items-center justify-center bg-gray-100 z-10">
              <div className="text-center p-4">
                <p className="text-red-600 mb-2">Erreur de chargement</p>
                <button
                  onClick={handleDownload}
                  className="px-4 py-2 bg-dhl-red text-white rounded-md hover:bg-red-700 transition-colors"
                >
                  Telecharger le fichier
                </button>
              </div>
            </div>
          )}

          {isImage ? (
            <div className="w-full h-full flex items-center justify-center p-4 overflow-auto">
              <img
                src={pdfUrl}
                alt={title}
                className="max-w-full max-h-full object-contain"
                onLoad={() => setLoading(false)}
                onError={() => {
                  setLoading(false)
                  setError('Failed to load image')
                }}
              />
            </div>
          ) : (
            <iframe
              src={pdfUrl}
              className="w-full h-full"
              onLoad={() => setLoading(false)}
              onError={() => {
                setLoading(false)
                setError('Failed to load PDF')
              }}
              title={title}
            />
          )}
        </div>
      </div>
    </div>
  )
}

export default PdfViewerModal
